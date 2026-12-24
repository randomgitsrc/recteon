"""HTML render service: sibling resource injection.

Replicates and extends sibling resource inlining under strict opaque-origin
sandbox isolation (`sandbox="allow-scripts allow-forms"`, no `allow-same-origin`):
- CSS `<link rel="stylesheet">` + `@import` + `url(...)` + inline `style="url(...)"`
- Media `<img/video/audio/source/track src>`, `<img/source srcset>`, SVG-as-img, favicons
- Classic `<script src>` and ES modules (`<script type="module">` + `<script type="importmap">`)
- Read-only in-memory virtual asset bridge for sibling `fetch()` / `XMLHttpRequest`
- Sibling HTML `<a href>` click interception via `postMessage`
- Machine-readable `recteon-inject-report` + parent `postMessage` relay
"""

from __future__ import annotations

import base64
import json
import mimetypes
import posixpath
import re
from dataclasses import dataclass, field

from bs4 import BeautifulSoup

_BYPASS_PREFIXES = ("http://", "https://", "data:", "blob:", "mailto:", "tel:", "//", "#", "/")

_MAX_INJECT_IDS = 40
_MAX_INJECT_FILE_BYTES = 2 * 1024 * 1024
_MAX_INJECT_TOTAL_BYTES = 8 * 1024 * 1024
_BINARY_SIZE_LIMIT = 768 * 1024  # single source; consumed by api/files.py
_CSS_RECURSION_LIMIT = 3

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
_FETCH_OR_XHR_RE = re.compile(r"\b(?:fetch|XMLHttpRequest|Request)\b")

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


def build_skip_report_html(
    *,
    requested: int,
    inlined: int,
    skipped: list[dict],
) -> str:
    """Serialize the inject report as a machine-readable JSON script block.

    `<` is escaped so a user-controlled `path` cannot close the script element
    early (P2-design R15).

    Every `reason` is validated against `REASONS` here, at the single
    serialization exit, so a producer cannot silently emit a seventh reason.
    """
    unknown = {item["reason"] for item in skipped} - REASONS
    if unknown:
        raise ValueError(f"unknown skip reason(s): {sorted(unknown)}")
    report = {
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
    payload = json.dumps(report, ensure_ascii=False).replace("<", "\\u003c")
    relay = (
        '<script data-recteon-bridge="report">(function(){try{'
        f'var el=document.getElementById("{REPORT_ID}");'
        'if(el&&window.parent&&window.parent!==window){'
        'window.parent.postMessage({type:"recteon:inject-report",'
        'report:JSON.parse(el.textContent||"{}")},"*");}'
        "}catch(e){}})();</script>"
    )
    return f'<script type="application/json" id="{REPORT_ID}">{payload}</script>{relay}'


def normalize_ref(ref: str) -> str | None:
    """Normalize a reference for matching, returning None if it should be skipped.

    Mirrors the frontend `normalizeRef`: skip absolute/protocol/blob/data refs,
    strip leading `./`, query strings, and hash fragments.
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


def _is_mjs_file(f: SiblingFileData) -> bool:
    return f.filename.lower().endswith(".mjs") or bool(f.path and f.path.lower().endswith(".mjs"))


def _is_html_file(f: SiblingFileData) -> bool:
    if f.language and f.language.lower() == "html":
        return True
    name = (f.path or f.filename).lower()
    return any(name.endswith(ext) for ext in _HTML_EXTENSIONS)


def _is_data_file(f: SiblingFileData) -> bool:
    if f.is_binary:
        return False
    name = (f.path or f.filename).lower()
    return any(name.endswith(ext) for ext in _DATA_EXTENSIONS)


def _sibling_canonical_key(f: SiblingFileData) -> str:
    if f.path:
        norm = normalize_ref(f.path)
        if norm:
            return norm
    return normalize_ref(f.filename) or f.filename


def _sibling_keys(f: SiblingFileData) -> list[str]:
    """Collect all normalized keys that identify this sibling for matching."""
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


def _lookup_key(key: str, mapping: dict) -> str | None:
    if key in mapping:
        return key
    norm = posixpath.normpath(key)
    if norm in mapping:
        return norm
    basename = posixpath.basename(key)
    if basename and basename != key and basename in mapping:
        return basename
    return None


def _resolve_relative_key(spec: str, base_path: str | None, mapping: dict) -> str | None:
    """Resolve a relative module/asset specifier against an optional base_path."""
    if not spec:
        return None
    spec = spec.strip()
    if not spec or spec.startswith(("http://", "https://", "data:", "blob:", "//", "recteon-mod:")):
        return None
    clean = spec.split("#", 1)[0].split("?", 1)[0].strip()
    if not clean:
        return None
    if base_path and (clean.startswith("./") or clean.startswith("../")):
        base_dir = posixpath.dirname(base_path)
        joined = posixpath.normpath(posixpath.join(base_dir, clean)) if base_dir else posixpath.normpath(clean)
        if joined.startswith("./"):
            joined = joined[2:]
        if joined in mapping:
            return joined
    norm = normalize_ref(clean)
    if norm:
        return _lookup_key(norm, mapping)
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
    text_owners: dict[str, SiblingFileData] | None = None,
    binary_owners: dict[str, SiblingFileData] | None = None,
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
        key = _lookup_key(ref, text_map)
        if key is None:
            return m.group(0)
        if key in visited:
            return m.group(0)
        visited.add(key)
        _mark_text(key)
        resolved = _process_css_refs(
            text_map[key],
            text_map,
            binary_map,
            svg_keys,
            depth + 1,
            visited,
            text_owners=text_owners,
            binary_owners=binary_owners,
            consumed_out=consumed_out,
        )
        return resolved

    css_content = _IMPORT_RE.sub(_replace_import, css_content)

    def _replace_url(m: re.Match) -> str:
        ref = m.group(1)
        if ref.startswith(("http://", "https://", "data:", "blob:", "#", "/")):
            return m.group(0)
        bkey = _lookup_key(ref, binary_map)
        if bkey is not None:
            f = binary_map[bkey]
            _mark_binary(bkey)
            return f"url(data:{f.mime_type or 'application/octet-stream'};base64,{f.content})"
        tkey = _lookup_key(ref, text_map)
        if tkey is not None and tkey in svg_keys:
            svg = text_map[tkey]
            _mark_text(tkey)
            return f"url(data:image/svg+xml;charset=utf-8,{svg})"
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
) -> str:
    """Rewrite relative URLs inside an HTML `srcset` attribute to inline data URIs."""
    parts = [p.strip() for p in srcset.split(",") if p.strip()]
    rewritten: list[str] = []
    for part in parts:
        if part.startswith("data:"):
            rewritten.append(part)
            continue
        tokens = part.split(None, 1)
        url = tokens[0]
        descriptor = f" {tokens[1]}" if len(tokens) > 1 else ""
        key = normalize_ref(url)
        if not key:
            rewritten.append(part)
            continue
        bkey = _lookup_key(key, binary_map)
        if bkey is not None:
            f = binary_map[bkey]
            consumed.add(id(f))
            rewritten.append(
                f"data:{f.mime_type or 'application/octet-stream'};base64,{f.content}{descriptor}"
            )
            continue
        tkey = _lookup_key(key, text_map)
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
    import_map: dict[str, str],
    in_progress: set[int],
    used_text_keys: set[str],
    consumed: set[int],
) -> str:
    """Rewrite local ES module specifiers to `recteon-mod:<key>` and populate `import_map`."""

    def _register_target(spec: str) -> str | None:
        resolved = _resolve_relative_key(spec, base_path, js_map)
        if resolved is None:
            return None
        target = js_map[resolved]
        canonical = _sibling_canonical_key(target)
        bare = f"recteon-mod:{canonical}"
        for k in _sibling_keys(target):
            used_text_keys.add(k)
        consumed.add(id(target))
        if bare not in import_map and id(target) not in in_progress:
            in_progress.add(id(target))
            rewritten_target = _rewrite_esm_source(
                target.content,
                canonical,
                js_map,
                import_map,
                in_progress,
                used_text_keys,
                consumed,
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
) -> str:
    """Build the read-only in-memory fetch/XHR bridge and sibling HTML navigation script."""
    parts: list[str] = ["(function(){"]
    if virtual_assets:
        payload = json.dumps(virtual_assets, ensure_ascii=False).replace("<", "\\u003c")
        parts.append(
            f"var A={payload};"
            "function norm(u){"
            "if(typeof u!=='string')return null;"
            "u=u.trim();"
            "if(!u||/^(https?:|data:|blob:|mailto:|tel:|\\/\\/|#)/i.test(u))return null;"
            "u=u.split('#')[0].split('?')[0];"
            "var segs=u.replace(/^\\/+/, '').split('/');"
            "var out=[];"
            "for(var i=0;i<segs.length;i++){"
            "var s=segs[i];if(!s||s==='.')continue;"
            "if(s==='..'){if(out.length)out.pop();}else{out.push(s);}}"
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
            "var origFetch=window.fetch;"
            "if(typeof origFetch==='function'){"
            "window.fetch=function(input,init){"
            "var url=typeof input==='string'?input:(input&&typeof input.url==='string'?input.url:String(input||''));"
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
            "},true);"
        )
    parts.append("})();")
    return "".join(parts)


def inject_resources(
    html: str,
    siblings: list[SiblingFileData],
    *,
    skipped_out: list[dict] | None = None,
    file_ids: dict[int, int] | None = None,
) -> str:
    """Inject sibling files into HTML under opaque-origin sandbox isolation.

    CSS: `<link rel="stylesheet" href>` -> inline `<style>`, plus inline `style="url(...)"`
    JS:  `<script src>` -> inline `<script>`; `<script type="module">` -> ES module importmap
    Media: `img/video/audio/source/track[src]` and `img/source[srcset]` -> data URI
    SVG: `img[src]` / `srcset` matching text SVG -> `data:image/svg+xml` inline
    Favicon: `<link rel="icon" href>` -> data URI
    Data/Assets: read-only in-memory `fetch`/`XMLHttpRequest` virtual asset bridge
    Sibling HTML: `<a href="./other.html">` -> `postMessage` navigation trigger

    Siblings not referenced in the HTML but explicitly requested are appended
    to `<head>` (CSS) or `<body>` end (classic JS).

    When `skipped_out` is given, every sibling that no consumption path reached
    is appended to it with `reason="not_injectable"` (P2-design D7/R17).
    `file_ids` maps `id(sibling)` -> `File.id` so those entries carry the
    `file_id` the frozen `skipped[]` schema requires (P2-design D7); it is
    mandatory whenever `skipped_out` is used.
    """
    if not siblings:
        return html

    if skipped_out is not None and file_ids is None:
        raise ValueError("file_ids is required when skipped_out is provided")

    soup = BeautifulSoup(html, "html.parser")

    text_siblings = [f for f in siblings if not f.is_binary]
    binary_siblings = [f for f in siblings if f.is_binary]

    consumed: set[int] = set()

    text_owners: dict[str, SiblingFileData] = {}
    text_map: dict[str, str] = {}
    js_map: dict[str, SiblingFileData] = {}
    html_map: dict[str, SiblingFileData] = {}
    for f in text_siblings:
        kind = _detect_kind(f)
        is_html = _is_html_file(f)
        for k in _sibling_keys(f):
            text_map[k] = f.content
            text_owners[k] = f
            if kind == "js":
                js_map[k] = f
            if is_html:
                html_map[k] = f

    svg_keys: set[str] = set()
    for f in text_siblings:
        if _is_svg_file(f):
            for k in _sibling_keys(f):
                svg_keys.add(k)

    binary_owners: dict[str, SiblingFileData] = {}
    binary_map: dict[str, SiblingFileData] = {}
    for f in binary_siblings:
        by_name = normalize_ref(f.filename)
        if by_name:
            binary_map[by_name] = f
            binary_owners[by_name] = f
        if f.path:
            by_path = normalize_ref(f.path)
            if by_path and by_path != by_name:
                binary_map[by_path] = f
                binary_owners[by_path] = f
                basename = posixpath.basename(by_path)
                if basename and basename != by_path and basename != by_name:
                    binary_map[basename] = f
                    binary_owners[basename] = f

    used_text_keys: set[str] = set()

    # 1. Stylesheets
    for link in soup.find_all("link", rel="stylesheet"):
        href = link.get("href")
        key = normalize_ref(href or "")
        if not key:
            continue
        resolved = _lookup_key(key, text_map)
        if resolved is None:
            continue
        used_text_keys.add(resolved)
        consumed.add(id(text_owners[resolved]))
        style = soup.new_tag("style")
        processed = _process_css_refs(
            text_map[resolved],
            text_map,
            binary_map,
            svg_keys,
            text_owners=text_owners,
            binary_owners=binary_owners,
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
                text_owners=text_owners,
                binary_owners=binary_owners,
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
                None,
                js_map,
                import_map,
                in_progress_modules,
                used_text_keys,
                consumed,
            )
            script.string = rewritten

    for script in list(soup.find_all("script", src=True)):
        src = script.get("src")
        key = normalize_ref(src or "")
        if not key:
            continue
        resolved = _lookup_key(key, text_map)
        if resolved is None:
            continue
        type_attr = script.get("type")
        if type_attr and type_attr not in ("text/javascript", "module"):
            continue
        owner = text_owners[resolved]
        used_text_keys.add(resolved)
        for k in _sibling_keys(owner):
            used_text_keys.add(k)
        consumed.add(id(owner))

        code = text_map[resolved]
        script_corpus_parts.append(code)
        if type_attr == "module":
            code = _rewrite_esm_source(
                code,
                _sibling_canonical_key(owner),
                js_map,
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

    # 3. Unreferenced CSS / classic JS fallback
    for f in text_siblings:
        kind = _detect_kind(f)
        if not kind:
            continue
        if id(f) in consumed or any(k in used_text_keys for k in _sibling_keys(f)):
            continue
        if kind == "css":
            head = _ensure_head(soup)
            style = soup.new_tag("style")
            processed = _process_css_refs(
                f.content,
                text_map,
                binary_map,
                svg_keys,
                text_owners=text_owners,
                binary_owners=binary_owners,
                consumed_out=consumed,
            )
            style.string = f"/* injected from: {f.filename} */\n{_escape_inline_style(processed)}"
            head.append(style)
            consumed.add(id(f))
        elif kind == "js":
            if _is_mjs_file(f):
                continue
            inline = soup.new_tag("script")
            inline.string = f"/* injected from: {f.filename} */\n{_escape_inline_script(f.content)}"
            inline_scripts_to_append.append(inline)
            script_corpus_parts.append(f.content)
            consumed.add(id(f))

    # 4. Media src & srcset
    safe_src_tags = ("img", "video", "audio", "source", "track")
    for tag_name in safe_src_tags:
        for el in soup.find_all(tag_name, src=True):
            src = el.get("src")
            key = normalize_ref(src or "")
            if not key:
                continue
            bkey = _lookup_key(key, binary_map)
            if bkey is not None:
                f = binary_map[bkey]
                el["src"] = f"data:{f.mime_type or 'application/octet-stream'};base64,{f.content}"
                consumed.add(id(f))
                continue
            tkey = _lookup_key(key, text_map)
            if tkey is not None and tkey in svg_keys:
                el["src"] = f"data:image/svg+xml;charset=utf-8,{text_map[tkey]}"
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
                )

    # 5. Favicon links
    for link in soup.find_all("link"):
        rel = link.get("rel")
        if not rel:
            continue
        rel_vals = rel if isinstance(rel, list) else [rel]
        rel_lower = " ".join(rel_vals).lower()
        if "icon" not in rel_lower and "shortcut icon" not in rel_lower:
            continue
        href = link.get("href")
        key = normalize_ref(href or "")
        if not key:
            continue
        bkey = _lookup_key(key, binary_map)
        if bkey is None:
            continue
        f = binary_map[bkey]
        link["href"] = f"data:{f.mime_type or 'application/octet-stream'};base64,{f.content}"
        consumed.add(id(f))

    # 6. Sibling HTML navigation (<a href="./other.html">)
    nav_wired = False
    if file_ids is not None and html_map:
        for anchor in soup.find_all("a", href=True):
            href = anchor.get("href")
            key = normalize_ref(href or "")
            if not key:
                continue
            hkey = _lookup_key(key, html_map)
            if hkey is None:
                continue
            target_html = html_map[hkey]
            target_fid = file_ids.get(id(target_html))
            if target_fid is None:
                continue
            anchor["data-recteon-nav-file-id"] = str(target_fid)
            consumed.add(id(target_html))
            nav_wired = True

    # 7. Read-only in-memory virtual asset bridge for fetch() / XMLHttpRequest
    script_corpus = "\n".join(script_corpus_parts)
    has_fetch_or_xhr = bool(_FETCH_OR_XHR_RE.search(script_corpus))
    virtual_assets: dict[str, dict[str, object]] = {}
    if has_fetch_or_xhr:
        # Track basename collisions so ambiguous basenames don't shadow each other.
        basename_counts: dict[str, int] = {}
        for f in siblings:
            base = posixpath.basename(_sibling_canonical_key(f))
            basename_counts[base] = basename_counts.get(base, 0) + 1

        for f in siblings:
            if _detect_kind(f) in ("css", "js"):
                continue
            keys = _sibling_keys(f)
            explicitly_referenced = any(k in script_corpus for k in keys)
            if not (_is_data_file(f) or explicitly_referenced):
                continue
            canonical = _sibling_canonical_key(f)
            entry_payload: dict[str, object] = {
                "m": f.mime_type or "application/octet-stream"
                if f.is_binary
                else _guess_text_mime(f),
                "b": f.is_binary,
                "d": f.content,
            }
            virtual_assets[canonical] = entry_payload
            base = posixpath.basename(canonical)
            if base and base != canonical and basename_counts.get(base, 0) == 1:
                virtual_assets[base] = entry_payload
            consumed.add(id(f))

    # 8. Insert <script type="importmap"> and runtime bridge at the top of <head>
    # Order matters: importmap MUST precede any <script type="module">, and the
    # virtual asset bridge MUST precede user scripts that call fetch()/XHR.
    head_inserts = []
    if import_map:
        im_tag = soup.new_tag("script", type="importmap")
        im_payload = json.dumps({"imports": import_map}, ensure_ascii=False).replace(
            "<", "\\u003c"
        )
        im_tag.string = im_payload
        head_inserts.append(im_tag)

    if virtual_assets or nav_wired:
        bridge_tag = soup.new_tag("script")
        bridge_tag["data-recteon-bridge"] = "runtime"
        bridge_tag.string = _build_runtime_bridge_script(virtual_assets, enable_nav=nav_wired)
        head_inserts.append(bridge_tag)

    if head_inserts:
        head = _ensure_head(soup)
        for idx, tag in enumerate(head_inserts):
            head.insert(idx, tag)

    if inline_scripts_to_append:
        if soup.body is None:
            body = soup.new_tag("body")
            if soup.html is None:
                html_tag = soup.new_tag("html")
                html_tag.append(body)
                soup.append(html_tag)
            else:
                soup.html.append(body)
        for s in inline_scripts_to_append:
            soup.body.append(s)

    if skipped_out is not None:
        for f in siblings:
            if id(f) in consumed:
                continue
            skipped_out.append(
                {
                    "file_id": file_ids[id(f)],
                    "filename": f.filename,
                    "path": f.path,
                    "reason": "not_injectable",
                    "size": None,
                }
            )

    return str(soup)
