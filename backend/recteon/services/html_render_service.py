"""HTML render service: reference-driven sibling resource injection.

Resolves and inlines sibling resources strictly by the active HTML page's
reference graph under opaque-origin sandbox isolation
(`sandbox="allow-scripts allow-forms"`, no `allow-same-origin`):
- CSS `<link rel="stylesheet">` + transitive `@import` + `url(...)` + inline `style="url(...)"`
- Media `<img/video/audio/source/track src>`, `<img/source srcset>`, SVG-as-img, favicons
- Classic `<script src>` and ES modules (`<script type="module">` + `<script type="importmap">`)
- Read-only in-memory virtual asset bridge for sibling `fetch()` / `Request` / `XMLHttpRequest`
- Sibling HTML `<a href>` click interception via `postMessage`
- Server-trusted machine-readable `recteon-inject-report` (no untrusted iframe report relay)
"""

from __future__ import annotations

import base64
import json
import mimetypes
import posixpath
import re
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import quote

from bs4 import BeautifulSoup

# Bypass external/special URLs, protocol-relative URLs ("//"), and in-page anchors ("#"),
# while allowing root-relative entry paths ("/shared/theme.css").
_BYPASS_PREFIXES = ("http://", "https://", "data:", "blob:", "mailto:", "tel:", "//", "#")

_MAX_INJECT_IDS = 40
_MAX_INJECT_FILE_BYTES = 2 * 1024 * 1024
_MAX_INJECT_TOTAL_BYTES = 8 * 1024 * 1024
_BINARY_SIZE_LIMIT = 768 * 1024  # single source; consumed by api/files.py
_CSS_RECURSION_LIMIT = 3
_ESM_RECURSION_LIMIT = 12

REPORT_ID = "recteon-inject-report"

REASONS = frozenset(
    {
        "count_limit",
        "file_too_large",
        "binary_too_large",
        "total_budget",
        "not_found",
        "not_injectable",
    }
)

_IMPORT_RE = re.compile(r'@import\s+(?:url\(\s*[\'"]?|[\'"])([^\'")\s]+)[\'"]?\s*\)?\s*;')
_URL_RE = re.compile(r'url\(\s*[\'"]?([^\'")\s]+)[\'"]?\s*\)')

# ES module static import/export and dynamic import() specifiers.
_ESM_FROM_RE = re.compile(
    r"""(?P<prefix>\b(?:import|export)\s+(?:[^'"\n;]*?\s+from\s+)?)(?P<quote>['"])(?P<spec>[^'"]+)(?P=quote)"""
)
_ESM_DYNAMIC_RE = re.compile(
    r"""(?P<prefix>\bimport\s*\(\s*)(?P<quote>['"])(?P<spec>[^'"]+)(?P=quote)(?P<suffix>\s*\))"""
)
_FETCH_OR_XHR_RE = re.compile(r"\bfetch\s*\(|\bnew\s+(?:XMLHttpRequest|Request)\s*\(")
# Quoted string literals that look like relative/root-relative asset paths in JS.
_JS_STRING_LITERAL_RE = re.compile(r"""(['"])([^'"\n\r]{1,256})\1""")

_DATA_EXTENSIONS = frozenset(
    {".json", ".csv", ".tsv", ".xml", ".yaml", ".yml", ".geojson", ".txt"}
)
_HTML_EXTENSIONS = frozenset({".html", ".htm"})
_JS_EXTENSIONS = frozenset({".js", ".mjs"})


@dataclass
class SiblingFileData:
    filename: str
    path: str | None
    content: str
    language: str | None
    is_binary: bool
    mime_type: str | None


@dataclass
class InjectSelection:
    """Result of parsing `?inject=`: accepted ids plus the ones over the cap."""

    selected: list[int] = field(default_factory=list)
    overflow: list[int] = field(default_factory=list)


def build_skip_report_dict(
    *,
    requested: int,
    inlined: int,
    skipped: list[dict],
) -> dict[str, Any]:
    """Build and validate the server-authoritative inject report dictionary."""
    unknown = {item["reason"] for item in skipped} - REASONS
    if unknown:
        raise ValueError(f"unknown skip reason(s): {sorted(unknown)}")
    return {
        "version": 1,
        "limits": {
            "maxInjectIds": _MAX_INJECT_IDS,
            "maxFileBytes": _MAX_INJECT_FILE_BYTES,
            "maxTotalBytes": _MAX_INJECT_TOTAL_BYTES,
        },
        "requested": requested,
        "inlined": inlined,
        "skipped": skipped,
    }


def build_skip_report_html(
    *,
    requested: int,
    inlined: int,
    skipped: list[dict],
) -> str:
    """Serialize the inject report as a passive machine-readable JSON script block.

    `<` is escaped so a user-controlled `path` cannot close the script element
    early (P2-design R15). Note: diagnostics for the host UI are served via the
    server-authoritative `/render-report` endpoint rather than trusting
    untrusted iframe `postMessage`.
    """
    report = build_skip_report_dict(requested=requested, inlined=inlined, skipped=skipped)
    payload = json.dumps(report, ensure_ascii=False).replace("<", "\\u003c")
    return f'<script type="application/json" id="{REPORT_ID}">{payload}</script>'


def normalize_ref(ref: str) -> str | None:
    """Normalize a reference for matching, returning None if it should be skipped.

    Skips external/protocol/blob/data/hash refs, strips query strings and hash
    fragments, and normalizes leading `./` or `/` to a clean entry-relative path.
    """
    if not ref:
        return None
    ref = ref.strip()
    if not ref:
        return None
    for p in _BYPASS_PREFIXES:
        if ref.startswith(p):
            return None
    ref = ref.split("#", 1)[0].split("?", 1)[0].strip()
    if not ref:
        return None
    if ref.startswith("/"):
        ref = ref.lstrip("/")
    while ref.startswith("./"):
        ref = ref[2:]
    return ref if ref else None


def select_inject_ids(
    inject: str | None, main_file_id: int, limit: int = _MAX_INJECT_IDS
) -> InjectSelection:
    """Parse comma-separated inject IDs, dropping the main id and duplicates.

    The first `limit` unique sibling ids land in `selected`; the remainder land
    in `overflow` so the caller can account for them (BDD-38).
    """
    selection = InjectSelection()
    if not inject:
        return selection
    seen: set[int] = set()
    for token in inject.split(","):
        token = token.strip()
        if not token:
            continue
        try:
            fid = int(token)
        except ValueError:
            continue
        if fid == main_file_id or fid in seen:
            continue
        seen.add(fid)
        if len(selection.selected) < limit:
            selection.selected.append(fid)
        else:
            selection.overflow.append(fid)
    return selection


def _detect_kind(f: SiblingFileData) -> str | None:
    """Detect file kind from extension or language. Returns "css", "js", or None."""
    targets = [f.filename.lower()]
    if f.path:
        targets.append(f.path.lower())
    for t in targets:
        if t.endswith(".css"):
            return "css"
        if t.endswith(".js") or t.endswith(".mjs"):
            return "js"
    if f.language:
        lang = f.language.lower()
        if lang == "css":
            return "css"
        if lang in ("javascript", "js"):
            return "js"
    return None


def _detect_record_kind(filename: str, path: str | None, language: str | None) -> str | None:
    targets = [filename.lower()]
    if path:
        targets.append(path.lower())
    for t in targets:
        if t.endswith(".css"):
            return "css"
        if t.endswith(".js") or t.endswith(".mjs"):
            return "js"
    if language:
        lang = language.lower()
        if lang == "css":
            return "css"
        if lang in ("javascript", "js"):
            return "js"
    return None


def _is_html_name(filename: str, path: str | None, language: str | None) -> bool:
    if language and language.lower() == "html":
        return True
    name = (path or filename).lower()
    return any(name.endswith(ext) for ext in _HTML_EXTENSIONS)


def _is_html_file(f: SiblingFileData) -> bool:
    return _is_html_name(f.filename, f.path, f.language)


def _is_data_name(filename: str, path: str | None, is_binary: bool) -> bool:
    if is_binary:
        return False
    name = (path or filename).lower()
    return any(name.endswith(ext) for ext in _DATA_EXTENSIONS)


def _is_data_file(f: SiblingFileData) -> bool:
    return _is_data_name(f.filename, f.path, f.is_binary)


def _canonical_path(filename: str, path: str | None) -> str:
    raw = path or filename
    norm = normalize_ref(raw)
    if norm:
        cleaned = posixpath.normpath(norm)
        if cleaned not in (".", "") and not cleaned.startswith(".."):
            return cleaned
    return filename


def _sibling_canonical_key(f: SiblingFileData) -> str:
    return _canonical_path(f.filename, f.path)


def _sibling_keys(f: SiblingFileData) -> list[str]:
    """Collect normalized keys that identify this sibling for matching."""
    keys: list[str] = []
    by_name = normalize_ref(f.filename)
    if by_name:
        keys.append(by_name)
    if f.path:
        by_path = normalize_ref(f.path)
        if by_path and (not by_name or by_path != by_name):
            keys.append(by_path)
            basename = posixpath.basename(by_path)
            if basename and basename != by_path and basename != by_name:
                keys.append(basename)
    return keys


def _build_ambiguous_basenames(canonical_paths: list[str]) -> set[str]:
    counts: dict[str, int] = {}
    for cp in canonical_paths:
        base = posixpath.basename(cp)
        if base:
            counts[base] = counts.get(base, 0) + 1
    return {b for b, c in counts.items() if c > 1}


def _lookup_key(key: str, mapping: dict, ambiguous_basenames: set[str] | None = None) -> str | None:
    if key in mapping:
        return key
    norm = posixpath.normpath(key)
    if norm in mapping:
        return norm
    basename = posixpath.basename(key)
    if (
        basename
        and basename != key
        and (ambiguous_basenames is None or basename not in ambiguous_basenames)
        and basename in mapping
    ):
        return basename
    return None


def _resolve_ref(
    raw_ref: str,
    base_path: str | None,
    mapping: dict,
    ambiguous_basenames: set[str] | None = None,
) -> str | None:
    """Resolve a relative or root-relative reference against base_path with ambiguity guard.

    - Root-relative (`/shared/theme.css`) resolves strictly from entry root.
    - Relative (`./local.css`, `../shared/theme.css`, `img/logo.png`) resolves
      against `posixpath.dirname(base_path)` when `base_path` is provided, then
      falls back to entry root (for non-dot-prefixed paths) and finally to bare
      basename only when the basename is unambiguous.
    """
    if not raw_ref:
        return None
    ref = raw_ref.strip()
    if not ref or ref.startswith("recteon-mod:"):
        return None
    for p in _BYPASS_PREFIXES:
        if ref.startswith(p):
            return None
    clean = ref.split("#", 1)[0].split("?", 1)[0].strip()
    if not clean:
        return None

    is_root_relative = clean.startswith("/")
    is_explicit_relative = clean.startswith("./") or clean.startswith("../")

    if is_root_relative:
        norm = posixpath.normpath(clean.lstrip("/"))
        if norm in (".", "") or norm.startswith(".."):
            return None
        if norm in mapping:
            return norm
        base = posixpath.basename(norm)
        if base and (ambiguous_basenames is None or base not in ambiguous_basenames) and base in mapping:
            return base
        return None

    if base_path:
        base_dir = posixpath.dirname(base_path)
        joined = posixpath.normpath(posixpath.join(base_dir, clean)) if base_dir else posixpath.normpath(clean)
        if joined.startswith("./"):
            joined = joined[2:]
        if joined not in (".", "") and not joined.startswith("..") and joined in mapping:
            return joined

    if not is_explicit_relative or not base_path:
        norm = posixpath.normpath(clean)
        if norm.startswith("./"):
            norm = norm[2:]
        if norm not in (".", "") and not norm.startswith("..") and norm in mapping:
            return norm

    # Basename fallback ONLY when unambiguous
    candidate = posixpath.basename(clean)
    if (
        candidate
        and (ambiguous_basenames is None or candidate not in ambiguous_basenames)
        and candidate in mapping
    ):
        return candidate
    return None


def _is_svg_file(f: SiblingFileData) -> bool:
    if f.language and f.language.lower() in ("xml", "svg"):
        return True
    return f.filename.lower().endswith(".svg")


def _guess_text_mime(f: SiblingFileData) -> str:
    if f.mime_type:
        return f.mime_type
    name = (f.path or f.filename).lower()
    if name.endswith(".json") or name.endswith(".geojson"):
        return "application/json; charset=utf-8"
    if name.endswith(".csv"):
        return "text/csv; charset=utf-8"
    if name.endswith(".tsv"):
        return "text/tab-separated-values; charset=utf-8"
    if name.endswith(".svg"):
        return "image/svg+xml; charset=utf-8"
    if name.endswith(".xml"):
        return "application/xml; charset=utf-8"
    if name.endswith((".yaml", ".yml")):
        return "text/yaml; charset=utf-8"
    if name.endswith((".html", ".htm")):
        return "text/html; charset=utf-8"
    if name.endswith((".js", ".mjs")):
        return "text/javascript; charset=utf-8"
    if name.endswith(".css"):
        return "text/css; charset=utf-8"
    guessed, _ = mimetypes.guess_type(name)
    if guessed:
        return f"{guessed}; charset=utf-8" if guessed.startswith("text/") else guessed
    return "text/plain; charset=utf-8"


def _ensure_head(soup: BeautifulSoup):
    if soup.head is not None:
        return soup.head
    head = soup.new_tag("head")
    if soup.html is not None:
        soup.html.insert(0, head)
    else:
        html_tag = soup.new_tag("html")
        html_tag.append(head)
        soup.append(html_tag)
    return head


def _process_css_refs(
    css_content: str,
    text_map: dict[str, str],
    binary_map: dict[str, SiblingFileData],
    svg_keys: set[str] | None = None,
    depth: int = 0,
    visited: set[str] | None = None,
    *,
    base_path: str | None = None,
    text_owners: dict[str, SiblingFileData] | None = None,
    binary_owners: dict[str, SiblingFileData] | None = None,
    text_ambiguous: set[str] | None = None,
    binary_ambiguous: set[str] | None = None,
    consumed_out: set[int] | None = None,
) -> str:
    if visited is None:
        visited = set()
    if svg_keys is None:
        svg_keys = set()

    if depth >= _CSS_RECURSION_LIMIT:
        return css_content

    def _mark_text(key: str) -> None:
        if text_owners is None or consumed_out is None:
            return
        owner = text_owners.get(key)
        if owner is not None:
            consumed_out.add(id(owner))

    def _mark_binary(key: str) -> None:
        if binary_owners is None or consumed_out is None:
            return
        owner = binary_owners.get(key)
        if owner is not None:
            consumed_out.add(id(owner))

    def _replace_import(m: re.Match) -> str:
        ref = m.group(1)
        key = _resolve_ref(ref, base_path, text_map, text_ambiguous)
        if key is None:
            return m.group(0)
        if key in visited:
            return m.group(0)
        visited.add(key)
        _mark_text(key)
        next_base = _sibling_canonical_key(text_owners[key]) if text_owners and key in text_owners else key
        resolved = _process_css_refs(
            text_map[key],
            text_map,
            binary_map,
            svg_keys,
            depth + 1,
            visited,
            base_path=next_base,
            text_owners=text_owners,
            binary_owners=binary_owners,
            text_ambiguous=text_ambiguous,
            binary_ambiguous=binary_ambiguous,
            consumed_out=consumed_out,
        )
        return resolved

    css_content = _IMPORT_RE.sub(_replace_import, css_content)

    def _replace_url(m: re.Match) -> str:
        ref = m.group(1)
        if ref.startswith(_BYPASS_PREFIXES):
            return m.group(0)
        bkey = _resolve_ref(ref, base_path, binary_map, binary_ambiguous)
        if bkey is not None:
            f = binary_map[bkey]
            _mark_binary(bkey)
            return f"url(data:{f.mime_type or 'application/octet-stream'};base64,{f.content})"
        tkey = _resolve_ref(ref, base_path, text_map, text_ambiguous)
        if tkey is not None and tkey in svg_keys:
            svg = text_map[tkey]
            _mark_text(tkey)
            encoded_svg = quote(svg, safe="")
            return f"url(data:image/svg+xml;charset=utf-8,{encoded_svg})"
        return m.group(0)

    css_content = _URL_RE.sub(_replace_url, css_content)

    return css_content


def _escape_inline_script(code: str) -> str:
    """Prevent literal </script> inside inlined JS from prematurely closing the tag."""
    return re.sub(r"</(script)", r"<\/\1", code, flags=re.IGNORECASE)


def _escape_inline_style(css: str) -> str:
    """Prevent literal </style> inside inlined CSS from prematurely closing the tag."""
    return re.sub(r"</(style)", r"<\/\1", css, flags=re.IGNORECASE)


def _rewrite_srcset(
    srcset: str,
    binary_map: dict[str, SiblingFileData],
    text_map: dict[str, str],
    svg_keys: set[str],
    text_owners: dict[str, SiblingFileData],
    used_text_keys: set[str],
    consumed: set[int],
    *,
    base_path: str | None = None,
    binary_ambiguous: set[str] | None = None,
    text_ambiguous: set[str] | None = None,
) -> str:
    """Rewrite relative/root-relative URLs inside an HTML `srcset` attribute to inline data URIs."""
    parts = [p.strip() for p in srcset.split(",") if p.strip()]
    rewritten: list[str] = []
    for part in parts:
        if part.startswith("data:"):
            rewritten.append(part)
            continue
        tokens = part.split(None, 1)
        url = tokens[0]
        descriptor = f" {tokens[1]}" if len(tokens) > 1 else ""
        bkey = _resolve_ref(url, base_path, binary_map, binary_ambiguous)
        if bkey is not None:
            f = binary_map[bkey]
            consumed.add(id(f))
            rewritten.append(
                f"data:{f.mime_type or 'application/octet-stream'};base64,{f.content}{descriptor}"
            )
            continue
        tkey = _resolve_ref(url, base_path, text_map, text_ambiguous)
        if tkey is not None and tkey in svg_keys:
            used_text_keys.add(tkey)
            consumed.add(id(text_owners[tkey]))
            svg_b64 = base64.b64encode(text_map[tkey].encode("utf-8")).decode("ascii")
            rewritten.append(f"data:image/svg+xml;base64,{svg_b64}{descriptor}")
            continue
        rewritten.append(part)
    return ", ".join(rewritten)


def _rewrite_esm_source(
    source: str,
    base_path: str | None,
    js_map: dict[str, SiblingFileData],
    js_ambiguous: set[str],
    import_map: dict[str, str],
    in_progress: set[int],
    used_text_keys: set[str],
    consumed: set[int],
    depth: int = 0,
) -> str:
    """Rewrite relative/root-relative ES module imports to `recteon-mod:<path>` bare specifiers."""
    if depth >= _ESM_RECURSION_LIMIT:
        return source

    def _register_target(spec: str) -> str | None:
        resolved = _resolve_ref(spec, base_path, js_map, js_ambiguous)
        if resolved is None:
            return None
        target = js_map[resolved]
        canonical = _sibling_canonical_key(target)
        bare = f"recteon-mod:{canonical}"
        used_text_keys.add(canonical)
        consumed.add(id(target))
        if bare not in import_map and id(target) not in in_progress:
            in_progress.add(id(target))
            rewritten_target = _rewrite_esm_source(
                target.content,
                canonical,
                js_map,
                js_ambiguous,
                import_map,
                in_progress,
                used_text_keys,
                consumed,
                depth + 1,
            )
            b64 = base64.b64encode(rewritten_target.encode("utf-8")).decode("ascii")
            import_map[bare] = f"data:text/javascript;base64,{b64}"
            in_progress.discard(id(target))
        return bare

    def _sub_from(m: re.Match) -> str:
        bare = _register_target(m.group("spec"))
        if bare is None:
            return m.group(0)
        return f"{m.group('prefix')}{m.group('quote')}{bare}{m.group('quote')}"

    def _sub_dynamic(m: re.Match) -> str:
        bare = _register_target(m.group("spec"))
        if bare is None:
            return m.group(0)
        return (
            f"{m.group('prefix')}{m.group('quote')}{bare}{m.group('quote')}{m.group('suffix')}"
        )

    out = _ESM_FROM_RE.sub(_sub_from, source)
    out = _ESM_DYNAMIC_RE.sub(_sub_dynamic, out)
    return out


def _build_runtime_bridge_script(
    virtual_assets: dict[str, dict[str, object]],
    *,
    enable_nav: bool,
    entry_dir: str = "",
) -> str:
    """Build the read-only in-memory fetch/Request/XHR bridge and sibling HTML navigation script."""
    parts: list[str] = ["(function(){"]
    if virtual_assets:
        payload = json.dumps(virtual_assets, ensure_ascii=False).replace("<", "\\u003c")
        entry_dir_js = json.dumps(entry_dir, ensure_ascii=False).replace("<", "\\u003c")
        parts.append(
            f"var A={payload};"
            f"var ENTRY_DIR={entry_dir_js};"
            "var DOC_BASE='';var DOC_ORIGIN='';"
            "try{var _u=new URL(window.location.href);DOC_ORIGIN=_u.origin+'/';DOC_BASE=_u.href.split(/[?#]/)[0].replace(/[^\\/]*$/,'');}catch(_){}"
            "function norm(u){"
            "if(typeof u!=='string')return null;"
            "u=u.trim();if(!u)return null;"
            "if(DOC_BASE&&u.indexOf(DOC_BASE)===0){u='./'+u.slice(DOC_BASE.length);}"
            "else if(DOC_ORIGIN&&u.indexOf(DOC_ORIGIN)===0){u='/'+u.slice(DOC_ORIGIN.length);}"
            "if(/^(https?:|data:|blob:|mailto:|tel:|\\/\\/|#)/i.test(u))return null;"
            "u=u.split('#')[0].split('?')[0].trim();if(!u)return null;"
            "var isRoot=u.charAt(0)==='/';"
            "var raw=isRoot?u.replace(/^\\/+/,''):(ENTRY_DIR?(ENTRY_DIR+'/'+u):u);"
            "var segs=raw.split('/');var out=[];"
            "for(var i=0;i<segs.length;i++){"
            "var s=segs[i];if(!s||s==='.')continue;"
            "if(s==='..'){if(out.length)out.pop();else return null;}else{out.push(s);}}"
            "return out.join('/');}"
            "function lookup(u){"
            "var k=norm(u);if(!k)return null;"
            "if(Object.prototype.hasOwnProperty.call(A,k))return A[k];"
            "var base=k.split('/').pop();"
            "if(base&&Object.prototype.hasOwnProperty.call(A,base))return A[base];"
            "return null;}"
            "function toBytes(b64){"
            "var bin=atob(b64);var arr=new Uint8Array(bin.length);"
            "for(var i=0;i<bin.length;i++)arr[i]=bin.charCodeAt(i);return arr;}"
            "var OrigReq=window.Request;"
            "if(typeof OrigReq==='function'){"
            "var WrappedRequest=function Request(input,init){"
            "var raw=typeof input==='string'?input:(input&&typeof input.__recteonRawUrl==='string'?input.__recteonRawUrl:(input instanceof URL?input.href:null));"
            "var inst=new OrigReq(input,init);"
            "if(raw!==null){try{Object.defineProperty(inst,'__recteonRawUrl',{value:raw,enumerable:false,configurable:true});}catch(_){}}"
            "return inst;};"
            "WrappedRequest.prototype=OrigReq.prototype;"
            "try{Object.setPrototypeOf(WrappedRequest,OrigReq);}catch(_){}"
            "window.Request=WrappedRequest;}"
            "var origFetch=window.fetch;"
            "if(typeof origFetch==='function'){"
            "window.fetch=function(input,init){"
            "var raw=(input&&typeof input.__recteonRawUrl==='string')?input.__recteonRawUrl:null;"
            "var url=raw!==null?raw:(typeof input==='string'?input:(input instanceof URL?input.href:(input&&typeof input.url==='string'?input.url:String(input||''))));"
            "var method=(init&&init.method)||(input&&input.method)||'GET';"
            "var mUpper=String(method).toUpperCase();"
            "if(mUpper==='GET'||mUpper==='HEAD'){"
            "var hit=lookup(url);"
            "if(hit){"
            "var body=mUpper==='HEAD'?null:(hit.b?toBytes(hit.d):hit.d);"
            "return Promise.resolve(new Response(body,{status:200,statusText:'OK',headers:{'Content-Type':hit.m}}));"
            "}}"
            "return origFetch.apply(this,arguments);};}"
            "var OrigXHR=window.XMLHttpRequest;"
            "if(typeof OrigXHR==='function'){"
            "var oOpen=OrigXHR.prototype.open;var oSend=OrigXHR.prototype.send;"
            "OrigXHR.prototype.open=function(m,u){this.__rM=String(m||'GET').toUpperCase();this.__rU=u;return oOpen.apply(this,arguments);};"
            "OrigXHR.prototype.send=function(){"
            "var hit=(this.__rM==='GET'||this.__rM==='HEAD')?lookup(this.__rU):null;"
            "if(!hit)return oSend.apply(this,arguments);"
            "var self=this;"
            "setTimeout(function(){"
            "var text=hit.b?'':hit.d;"
            "var resp=text;"
            "if(self.responseType==='json'){try{resp=JSON.parse(text);}catch(_){resp=null;}}"
            "else if(self.responseType==='arraybuffer'){resp=hit.b?toBytes(hit.d).buffer:new TextEncoder().encode(text).buffer;}"
            "else if(self.responseType==='blob'){resp=new Blob([hit.b?toBytes(hit.d):text],{type:hit.m});}"
            "Object.defineProperty(self,'readyState',{configurable:true,value:4});"
            "Object.defineProperty(self,'status',{configurable:true,value:200});"
            "Object.defineProperty(self,'statusText',{configurable:true,value:'OK'});"
            "Object.defineProperty(self,'responseText',{configurable:true,value:text});"
            "Object.defineProperty(self,'response',{configurable:true,value:resp});"
            "self.getResponseHeader=function(h){return String(h||'').toLowerCase()==='content-type'?hit.m:null;};"
            "self.dispatchEvent(new Event('readystatechange'));"
            "self.dispatchEvent(new Event('load'));"
            "self.dispatchEvent(new Event('loadend'));"
            "},0);};}"
        )
    if enable_nav:
        parts.append(
            "document.addEventListener('click',function(e){"
            "var a=e.target&&e.target.closest?e.target.closest('a[data-recteon-nav-file-id]'):null;"
            "if(!a)return;"
            "var fid=Number(a.getAttribute('data-recteon-nav-file-id'));"
            "if(!fid||!window.parent||window.parent===window)return;"
            "e.preventDefault();"
            "window.parent.postMessage({type:'recteon:navigate-file',fileId:fid},'*');"
            "});"
        )
    parts.append("})();")
    return "".join(parts)


def plan_referenced_sibling_ids(
    html: str,
    entry_path: str | None,
    entry_files: list[Any],
    main_file_id: int,
    storage: Any,
    entry_id: int,
    *,
    read_bytes_fn: Any = None,
) -> list[int]:
    """Plan the ordered list of sibling file IDs actually referenced by `html`.

    Walks direct HTML references plus transitive CSS (`@import`, `url(...)`),
    ES module (`import`/`export ... from`/`import(...)`), and script `fetch`/XHR
    data references without reading unrelated siblings from disk.
    """
    by_id: dict[int, Any] = {}
    all_map: dict[str, Any] = {}
    canonical_paths: list[str] = []

    for rec in entry_files:
        if rec.id == main_file_id:
            continue
        by_id[rec.id] = rec
        cp = _canonical_path(rec.filename, rec.path)
        canonical_paths.append(cp)

    ambiguous = _build_ambiguous_basenames(canonical_paths)
    for rec in by_id.values():
        cp = _canonical_path(rec.filename, rec.path)
        all_map[cp] = rec
        base = posixpath.basename(cp)
        if base and base not in ambiguous and base not in all_map:
            all_map[base] = rec

    selected_order: list[int] = []
    selected_set: set[int] = set()
    css_queue: list[tuple[Any, int]] = []
    js_queue: list[tuple[Any, int]] = []
    visited_css: set[int] = set()
    visited_js: set[int] = set()
    script_corpus_parts: list[str] = []

    def _add(rec: Any) -> None:
        if rec.id not in selected_set:
            selected_set.add(rec.id)
            selected_order.append(rec.id)

    def _read_text_safe(rec: Any) -> str | None:
        if rec.is_binary or (rec.size or 0) > _MAX_INJECT_FILE_BYTES:
            return None
        try:
            if read_bytes_fn is not None:
                raw = read_bytes_fn(rec)
            else:
                raw = storage.read_file(entry_id, rec.filename, rec.path)
            return raw.decode("utf-8", errors="replace")
        except Exception:
            return None

    norm_entry = _canonical_path(entry_path, None) if entry_path else None
    soup = BeautifulSoup(html, "html.parser")

    # 1. Stylesheets
    for link in soup.find_all("link", rel="stylesheet"):
        href = link.get("href")
        key = _resolve_ref(href or "", norm_entry, all_map, ambiguous)
        if key:
            rec = all_map[key]
            _add(rec)
            if rec.id not in visited_css:
                visited_css.add(rec.id)
                css_queue.append((rec, 0))

    # 1b. Inline style url(...)
    for el in soup.find_all(style=True):
        style_val = el.get("style")
        if isinstance(style_val, str) and "url(" in style_val.lower():
            for m in _URL_RE.finditer(style_val):
                key = _resolve_ref(m.group(1), norm_entry, all_map, ambiguous)
                if key:
                    _add(all_map[key])

    # 2. Scripts (inline + external)
    for script in soup.find_all("script"):
        src = script.get("src")
        type_attr = (script.get("type") or "").strip().lower()
        if not src:
            text = script.string or ""
            if text:
                script_corpus_parts.append(text)
                if type_attr == "module":
                    for rx in (_ESM_FROM_RE, _ESM_DYNAMIC_RE):
                        for m in rx.finditer(text):
                            key = _resolve_ref(m.group("spec"), norm_entry, all_map, ambiguous)
                            if key:
                                rec = all_map[key]
                                _add(rec)
                                if rec.id not in visited_js:
                                    visited_js.add(rec.id)
                                    js_queue.append((rec, 0))
            continue
        if type_attr and type_attr not in ("text/javascript", "application/javascript", "module"):
            continue
        key = _resolve_ref(src, norm_entry, all_map, ambiguous)
        if key:
            rec = all_map[key]
            _add(rec)
            if rec.id not in visited_js:
                visited_js.add(rec.id)
                js_queue.append((rec, 0))

    # 3. Media src & srcset
    for tag_name in ("img", "video", "audio", "source", "track"):
        for el in soup.find_all(tag_name, src=True):
            key = _resolve_ref(el.get("src") or "", norm_entry, all_map, ambiguous)
            if key:
                _add(all_map[key])
    for tag_name in ("img", "source"):
        for el in soup.find_all(tag_name, srcset=True):
            val = el.get("srcset")
            if isinstance(val, str):
                for part in val.split(","):
                    part = part.strip()
                    if not part or part.startswith("data:"):
                        continue
                    url = part.split(None, 1)[0]
                    key = _resolve_ref(url, norm_entry, all_map, ambiguous)
                    if key:
                        _add(all_map[key])

    # 4. Favicon links
    for link in soup.find_all("link"):
        rel = link.get("rel")
        if not rel:
            continue
        rel_lower = " ".join(rel if isinstance(rel, list) else [rel]).lower()
        if "icon" not in rel_lower:
            continue
        key = _resolve_ref(link.get("href") or "", norm_entry, all_map, ambiguous)
        if key:
            _add(all_map[key])

    # 5. Sibling HTML links
    for anchor in soup.find_all("a", href=True):
        key = _resolve_ref(anchor.get("href") or "", norm_entry, all_map, ambiguous)
        if key and _is_html_name(all_map[key].filename, all_map[key].path, all_map[key].language):
            _add(all_map[key])

    # 6. Transitive CSS (@import and url(...))
    while css_queue:
        rec, depth = css_queue.pop(0)
        if depth >= _CSS_RECURSION_LIMIT:
            continue
        css_text = _read_text_safe(rec)
        if not css_text:
            continue
        css_base = _canonical_path(rec.filename, rec.path)
        for m in _IMPORT_RE.finditer(css_text):
            key = _resolve_ref(m.group(1), css_base, all_map, ambiguous)
            if key:
                target = all_map[key]
                _add(target)
                if target.id not in visited_css:
                    visited_css.add(target.id)
                    css_queue.append((target, depth + 1))
        for m in _URL_RE.finditer(css_text):
            key = _resolve_ref(m.group(1), css_base, all_map, ambiguous)
            if key:
                _add(all_map[key])

    # 7. Transitive JS / ES modules
    while js_queue:
        rec, depth = js_queue.pop(0)
        if depth >= _ESM_RECURSION_LIMIT:
            continue
        js_text = _read_text_safe(rec)
        if not js_text:
            continue
        script_corpus_parts.append(js_text)
        js_base = _canonical_path(rec.filename, rec.path)
        for rx in (_ESM_FROM_RE, _ESM_DYNAMIC_RE):
            for m in rx.finditer(js_text):
                key = _resolve_ref(m.group("spec"), js_base, all_map, ambiguous)
                if key:
                    target = all_map[key]
                    _add(target)
                    if target.id not in visited_js:
                        visited_js.add(target.id)
                        js_queue.append((target, depth + 1))

    # 8. Referenced data / asset files for fetch() / Request / XMLHttpRequest
    corpus = "\n".join(script_corpus_parts)
    if corpus and _FETCH_OR_XHR_RE.search(corpus):
        # First pass: explicit string literal references resolved relative to entry_path
        for m in _JS_STRING_LITERAL_RE.finditer(corpus):
            lit = m.group(2).strip()
            if not lit or lit.startswith(_BYPASS_PREFIXES):
                continue
            key = _resolve_ref(lit, norm_entry, all_map, ambiguous)
            if key:
                rec = all_map[key]
                if _detect_record_kind(rec.filename, rec.path, rec.language) not in ("css", "js"):
                    _add(rec)
        # Second pass: fallback small data files for template/dynamic fetch paths (after explicit refs)
        for rec in by_id.values():
            if rec.id in selected_set:
                continue
            if _is_data_name(rec.filename, rec.path, rec.is_binary) and (rec.size or 0) <= _MAX_INJECT_FILE_BYTES:
                _add(rec)

    return selected_order


def inject_resources(
    html: str,
    siblings: list[SiblingFileData],
    *,
    entry_path: str | None = None,
    skipped_out: list[dict] | None = None,
    file_ids: dict[int, int] | None = None,
) -> str:
    """Inject referenced sibling resources into `html` under opaque-origin sandbox.

    Unreferenced CSS and JS files are intentionally NOT injected to prevent
    cross-page style/script pollution and unintended execution.
    """
    soup = BeautifulSoup(html, "html.parser")
    norm_entry = _canonical_path(entry_path, None) if entry_path else None
    entry_dir = posixpath.dirname(norm_entry) if norm_entry else ""

    text_siblings = [s for s in siblings if not s.is_binary]
    binary_siblings = [s for s in siblings if s.is_binary]
    consumed: set[int] = set()

    text_ambiguous = _build_ambiguous_basenames([_sibling_canonical_key(f) for f in text_siblings])
    js_siblings = [f for f in text_siblings if _detect_kind(f) == "js"]
    js_ambiguous = _build_ambiguous_basenames([_sibling_canonical_key(f) for f in js_siblings])
    html_siblings = [f for f in text_siblings if _is_html_file(f)]
    html_ambiguous = _build_ambiguous_basenames([_sibling_canonical_key(f) for f in html_siblings])
    binary_ambiguous = _build_ambiguous_basenames([_sibling_canonical_key(f) for f in binary_siblings])

    text_owners: dict[str, SiblingFileData] = {}
    text_map: dict[str, str] = {}
    js_map: dict[str, SiblingFileData] = {}
    html_map: dict[str, SiblingFileData] = {}
    svg_keys: set[str] = set()

    for f in text_siblings:
        cp = _sibling_canonical_key(f)
        base = posixpath.basename(cp)
        text_map[cp] = f.content
        text_owners[cp] = f
        if base and base != cp and base not in text_ambiguous and base not in text_map:
            text_map[base] = f.content
            text_owners[base] = f

        if _detect_kind(f) == "js":
            js_map[cp] = f
            if base and base != cp and base not in js_ambiguous and base not in js_map:
                js_map[base] = f

        if _is_html_file(f):
            html_map[cp] = f
            if base and base != cp and base not in html_ambiguous and base not in html_map:
                html_map[base] = f

        if _is_svg_file(f):
            svg_keys.add(cp)
            if base and base != cp and base not in text_ambiguous:
                svg_keys.add(base)

    binary_owners: dict[str, SiblingFileData] = {}
    binary_map: dict[str, SiblingFileData] = {}
    for f in binary_siblings:
        cp = _sibling_canonical_key(f)
        base = posixpath.basename(cp)
        binary_map[cp] = f
        binary_owners[cp] = f
        if base and base != cp and base not in binary_ambiguous and base not in binary_map:
            binary_map[base] = f
            binary_owners[base] = f

    used_text_keys: set[str] = set()

    # 1. Stylesheets
    for link in soup.find_all("link", rel="stylesheet"):
        href = link.get("href")
        resolved = _resolve_ref(href or "", norm_entry, text_map, text_ambiguous)
        if resolved is None:
            continue
        owner = text_owners[resolved]
        used_text_keys.add(resolved)
        consumed.add(id(owner))
        style = soup.new_tag("style")
        processed = _process_css_refs(
            text_map[resolved],
            text_map,
            binary_map,
            svg_keys,
            base_path=_sibling_canonical_key(owner),
            text_owners=text_owners,
            binary_owners=binary_owners,
            text_ambiguous=text_ambiguous,
            binary_ambiguous=binary_ambiguous,
            consumed_out=consumed,
        )
        style.string = f"/* injected from: {resolved} */\n{_escape_inline_style(processed)}"
        link.replace_with(style)

    # 1b. Inline style="...url(...)..." attributes
    for el in soup.find_all(style=True):
        style_val = el.get("style")
        if isinstance(style_val, str) and "url(" in style_val.lower():
            el["style"] = _process_css_refs(
                style_val,
                text_map,
                binary_map,
                svg_keys,
                base_path=norm_entry,
                text_owners=text_owners,
                binary_owners=binary_owners,
                text_ambiguous=text_ambiguous,
                binary_ambiguous=binary_ambiguous,
                consumed_out=consumed,
            )

    # 2. Scripts (classic + ES modules)
    import_map: dict[str, str] = {}
    in_progress_modules: set[int] = set()
    inline_scripts_to_append = []
    script_corpus_parts: list[str] = []

    # Rewrite inline <script type="module"> imports first
    for script in list(soup.find_all("script")):
        if script.get("src"):
            continue
        script_text = script.string or ""
        if script_text:
            script_corpus_parts.append(script_text)
        if script.get("type") == "module" and script_text:
            rewritten = _rewrite_esm_source(
                script_text,
                norm_entry,
                js_map,
                js_ambiguous,
                import_map,
                in_progress_modules,
                used_text_keys,
                consumed,
            )
            script.string = rewritten

    # Inline external <script src="...">
    for script in list(soup.find_all("script", src=True)):
        type_attr = script.get("type")
        if type_attr and type_attr not in ("text/javascript", "application/javascript", "module"):
            continue
        src = script.get("src")
        resolved = _resolve_ref(src or "", norm_entry, text_map, text_ambiguous)
        if resolved is None:
            continue
        owner = text_owners[resolved]
        used_text_keys.add(resolved)
        consumed.add(id(owner))
        code = text_map[resolved]
        script_corpus_parts.append(code)

        if type_attr == "module":
            code = _rewrite_esm_source(
                code,
                _sibling_canonical_key(owner),
                js_map,
                js_ambiguous,
                import_map,
                in_progress_modules,
                used_text_keys,
                consumed,
            )

        inline = soup.new_tag("script")
        if type_attr:
            inline["type"] = type_attr
        inline.string = f"/* injected from: {resolved} */\n{_escape_inline_script(code)}"
        script.decompose()
        inline_scripts_to_append.append(inline)

    # Include imported module source text in corpus so data files fetched inside
    # imported modules are also discovered by the virtual asset bridge.
    for f in text_siblings:
        if id(f) in consumed and _detect_kind(f) == "js":
            script_corpus_parts.append(f.content)

    # 3. Media src & srcset
    safe_src_tags = ("img", "video", "audio", "source", "track")
    for tag_name in safe_src_tags:
        for el in soup.find_all(tag_name, src=True):
            src = el.get("src")
            bkey = _resolve_ref(src or "", norm_entry, binary_map, binary_ambiguous)
            if bkey is not None:
                f = binary_map[bkey]
                el["src"] = f"data:{f.mime_type or 'application/octet-stream'};base64,{f.content}"
                consumed.add(id(f))
                continue
            tkey = _resolve_ref(src or "", norm_entry, text_map, text_ambiguous)
            if tkey is not None and tkey in svg_keys:
                el["src"] = f"data:image/svg+xml;charset=utf-8,{quote(text_map[tkey], safe='')}"
                used_text_keys.add(tkey)
                consumed.add(id(text_owners[tkey]))

    for tag_name in ("img", "source"):
        for el in soup.find_all(tag_name, srcset=True):
            srcset_val = el.get("srcset")
            if isinstance(srcset_val, str) and srcset_val.strip():
                el["srcset"] = _rewrite_srcset(
                    srcset_val,
                    binary_map,
                    text_map,
                    svg_keys,
                    text_owners,
                    used_text_keys,
                    consumed,
                    base_path=norm_entry,
                    binary_ambiguous=binary_ambiguous,
                    text_ambiguous=text_ambiguous,
                )

    # 4. Favicon links
    for link in soup.find_all("link"):
        rel = link.get("rel")
        if not rel:
            continue
        rel_vals = rel if isinstance(rel, list) else [rel]
        rel_lower = " ".join(rel_vals).lower()
        if "icon" not in rel_lower and "shortcut icon" not in rel_lower:
            continue
        href = link.get("href")
        bkey = _resolve_ref(href or "", norm_entry, binary_map, binary_ambiguous)
        if bkey is None:
            continue
        f = binary_map[bkey]
        link["href"] = f"data:{f.mime_type or 'application/octet-stream'};base64,{f.content}"
        consumed.add(id(f))

    # 5. Sibling HTML navigation (<a href="./other.html">)
    nav_wired = False
    if file_ids is not None and html_map:
        for anchor in soup.find_all("a", href=True):
            href = anchor.get("href")
            hkey = _resolve_ref(href or "", norm_entry, html_map, html_ambiguous)
            if hkey is None:
                continue
            target_html = html_map[hkey]
            target_fid = file_ids.get(id(target_html))
            if target_fid is None:
                continue
            anchor["data-recteon-nav-file-id"] = str(target_fid)
            consumed.add(id(target_html))
            nav_wired = True

    # 6. Read-only in-memory virtual asset bridge for fetch() / Request / XMLHttpRequest
    script_corpus = "\n".join(script_corpus_parts)
    has_fetch_or_xhr = bool(_FETCH_OR_XHR_RE.search(script_corpus))
    virtual_assets: dict[str, dict[str, object]] = {}
    if has_fetch_or_xhr:
        all_non_code = [f for f in siblings if _detect_kind(f) not in ("css", "js")]
        bridge_ambiguous = _build_ambiguous_basenames([_sibling_canonical_key(f) for f in all_non_code])

        # Collect paths explicitly referenced as string literals in scripts
        explicit_canonicals: set[str] = set()
        non_code_map: dict[str, SiblingFileData] = {}
        for f in all_non_code:
            cp = _sibling_canonical_key(f)
            non_code_map[cp] = f
            base = posixpath.basename(cp)
            if base and base != cp and base not in bridge_ambiguous and base not in non_code_map:
                non_code_map[base] = f

        for m in _JS_STRING_LITERAL_RE.finditer(script_corpus):
            lit = m.group(2).strip()
            resolved = _resolve_ref(lit, norm_entry, non_code_map, bridge_ambiguous)
            if resolved is not None:
                explicit_canonicals.add(_sibling_canonical_key(non_code_map[resolved]))

        for f in all_non_code:
            canonical = _sibling_canonical_key(f)
            if not (_is_data_file(f) or canonical in explicit_canonicals):
                continue
            entry_payload: dict[str, object] = {
                "m": f.mime_type or "application/octet-stream"
                if f.is_binary
                else _guess_text_mime(f),
                "b": f.is_binary,
                "d": f.content,
            }
            virtual_assets[canonical] = entry_payload
            base = posixpath.basename(canonical)
            if base and base != canonical and base not in bridge_ambiguous and base not in virtual_assets:
                virtual_assets[base] = entry_payload
            consumed.add(id(f))

    # 7. Inject <script type="importmap"> and runtime bridge before any module scripts
    head = _ensure_head(soup) if (import_map or virtual_assets or nav_wired) else None
    if import_map and head is not None:
        im_tag = soup.new_tag("script")
        im_tag["type"] = "importmap"
        im_tag.string = json.dumps({"imports": import_map}, ensure_ascii=False).replace(
            "<", "\\u003c"
        )
        head.insert(0, im_tag)

    if (virtual_assets or nav_wired) and head is not None:
        bridge_tag = soup.new_tag("script")
        bridge_tag["data-recteon-bridge"] = "runtime"
        bridge_tag.string = _build_runtime_bridge_script(
            virtual_assets, enable_nav=nav_wired, entry_dir=entry_dir
        )
        insert_pos = 1 if import_map else 0
        head.insert(insert_pos, bridge_tag)

    # 8. Append inlined scripts at end of body
    if inline_scripts_to_append:
        target_container = soup.body if soup.body is not None else soup
        for inline in inline_scripts_to_append:
            target_container.append(inline)

    if skipped_out is not None and file_ids is not None:
        for s in siblings:
            if id(s) not in consumed:
                fid = file_ids.get(id(s))
                if fid is not None:
                    skipped_out.append(
                        {
                            "file_id": fid,
                            "reason": "not_injectable",
                            "filename": s.filename,
                            "path": s.path,
                            "size": None,
                        }
                    )

    return str(soup)
