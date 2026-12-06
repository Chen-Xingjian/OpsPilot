{{- define "opspilot.validate" -}}
{{- if ne .Values.profile "n20-local" }}{{ fail "Only the explicit n20-local profile is implemented" }}{{ end -}}
{{- if not (regexMatch "^opspilot_n20_[a-f0-9]{32}$" .Values.database.name) }}{{ fail "A unique owned N20 database name is required" }}{{ end -}}
{{- if not (regexMatch "^pgvector/pgvector(:[A-Za-z0-9_.-]+)?@sha256:[a-f0-9]{64}$" .Values.database.image) }}{{ fail "The upstream database image must use an immutable pgvector digest" }}{{ end -}}
{{- if ne .Values.images.pullPolicy "Never" }}{{ fail "Local rehearsal images must be preloaded with pullPolicy Never" }}{{ end -}}
{{- if not (regexMatch "^https://127[.]0[.]0[.]1:[0-9]{4,5}$" .Values.runtime.origin) }}{{ fail "The local origin must be an explicit HTTPS loopback port" }}{{ end -}}
{{- if or .Values.api.enabled .Values.worker.enabled .Values.bootstrap.enabled }}
{{- $_ := required "A unique preloaded backend image tag is required" .Values.images.backend.tag -}}
{{- if eq .Values.images.backend.tag "latest" }}{{ fail "Mutable latest image tags are not allowed" }}{{ end -}}
{{- end }}
{{- if .Values.web.enabled }}
{{- $_ := required "A unique preloaded web image tag is required" .Values.images.web.tag -}}
{{- if eq .Values.images.web.tag "latest" }}{{ fail "Mutable latest image tags are not allowed" }}{{ end -}}
{{- end }}
{{- range $key, $value := .Values.runtime.environment }}
{{- if or (regexMatch "(?i)(password|secret|token|database_url|private_key)" $key) (has $key (list "OPSPILOT_CONTAINER_PROFILE" "OPSPILOT_N20_DATABASE_HOST" "OPSPILOT_AUTH_ORIGIN")) }}{{ fail "Secret or reserved runtime values cannot be placed in a ConfigMap" }}{{ end -}}
{{- end }}
{{- if .Values.ingress.cloudDeploymentVerified }}{{ fail "This local chart cannot certify cloud deployment" }}{{ end -}}
{{- end }}
{{- define "opspilot.podSecurity" -}}
runAsNonRoot: true
runAsUser: 10001
runAsGroup: 10001
fsGroup: 10001
seccompProfile:
  type: RuntimeDefault
{{- end }}
{{- define "opspilot.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end }}
{{- define "opspilot.backendImage" -}}
{{ .Values.images.backend.repository }}:{{ .Values.images.backend.tag }}
{{- end }}
