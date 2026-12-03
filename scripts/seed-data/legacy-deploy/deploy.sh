#!/bin/bash
set -euo pipefail
docker pull recteon/backend:1.2.0
kubectl rollout restart deployment/recteon-backend -n recteon
kubectl rollout status deployment/recteon-backend -n recteon --timeout=120s
