#!/bin/sh
set -e

ID="b3Wx9v9OI9VPlcNt"

WORKFLOWS=$(n8n list:workflow)

if ! echo "$WORKFLOWS" | grep -q "^${ID}|"; then
    n8n import:workflow --input=/workflows/triage-workflow.portable.json
fi

ACTIVE=$(n8n list:workflow --active=true)

if ! echo "$ACTIVE" | grep -q "^${ID}|"; then
    n8n publish:workflow --id="$ID"
fi

exec n8n start
