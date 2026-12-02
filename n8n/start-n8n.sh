#!/bin/sh
# Starts n8n with the workflow and the SMTP credential from this folder.
# Both are imported on every start (same IDs, so they are updated in place):
# the running instance always uses the version in the repository, also on a
# fresh machine. Changes made in the n8n editor are overwritten on restart;
# export them to triage-workflow.portable.json to keep them.
set -e

WORKFLOW_ID="b3Wx9v9OI9VPlcNt"

# SMTP credential for the local Mailpit service (no login, no TLS).
n8n import:credentials --input=/workflows/mailpit-smtp-credential.json
n8n import:workflow --input=/workflows/triage-workflow.portable.json

if ! n8n list:workflow --active=true | grep -q "^${WORKFLOW_ID}|"; then
    n8n publish:workflow --id="$WORKFLOW_ID"
fi

exec n8n start
