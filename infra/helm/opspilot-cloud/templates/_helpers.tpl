{{- define "opspilotCloud.validate" -}}
{{- if .Values.model.enabled -}}
{{- if ne .Values.model.modelId "apac.amazon.nova-lite-v1:0" }}{{ fail "Only the selected model is supported" }}{{ end -}}
{{- if or (empty .Values.model.authorizationReference) (empty .Values.model.budgetUsd) (empty .Values.model.estimatedCallUsd) (ne (len .Values.model.approvedDestinationRegions) 6) }}{{ fail "Cloud model activation requires authorization, allowances and every selected destination region" }}{{ end -}}
{{- if or (le (float64 .Values.model.budgetUsd) 0.0) (gt (float64 .Values.model.budgetUsd) 1000000.0) (le (float64 .Values.model.estimatedCallUsd) 0.0) (gt (float64 .Values.model.estimatedCallUsd) (float64 .Values.model.budgetUsd)) }}{{ fail "Cloud model allowances must be positive and permit at least one estimated call" }}{{ end -}}
{{- else -}}
{{- if or (not (empty .Values.model.modelId)) (not (empty .Values.model.authorizationReference)) (not (empty .Values.model.budgetUsd)) (not (empty .Values.model.estimatedCallUsd)) (not (empty .Values.model.approvedDestinationRegions)) (ne (int .Values.model.maxCalls) 1) }}{{ fail "Disabled cloud model must not retain activation fields" }}{{ end -}}
{{- end -}}
{{- if ne .Release.Namespace "opspilot" }}{{ fail "The approved workload namespace is opspilot" }}{{ end -}}
{{- if ne .Values.release.platform "linux/amd64" }}{{ fail "Cloud artifacts must target linux/amd64" }}{{ end -}}
{{- if not (regexMatch "^[a-f0-9]{40}$" .Values.release.sourceCommit) }}{{ fail "An exact image source commit is required" }}{{ end -}}
{{- if not (regexMatch "^[0-9]{12}$" .Values.accountId) }}{{ fail "An exact account is required" }}{{ end -}}
{{- if ne .Values.auth.origin (printf "https://%s" .Values.ingress.host) }}{{ fail "The trusted origin must match the HTTPS ingress host" }}{{ end -}}
{{- if or (eq .Values.ingress.host "localhost") (hasSuffix ".localhost" .Values.ingress.host) (hasSuffix ".local" .Values.ingress.host) (regexMatch "^[0-9.]+$" .Values.ingress.host) }}{{ fail "A real DNS host is required" }}{{ end -}}
{{- if not (hasPrefix (printf "%s." .Values.deploymentId) .Values.database.host) }}{{ fail "RDS endpoint must belong to the selected deployment" }}{{ end -}}
{{- if ne .Values.nodePool .Values.deploymentId }}{{ fail "The workload must select the reviewed deployment node pool" }}{{ end -}}
{{- if ne .Values.ingress.className .Values.deploymentId }}{{ fail "The ingress must select the reviewed deployment class" }}{{ end -}}
{{- range $name, $image := .Values.images -}}
{{- if not (hasPrefix (printf "%s.dkr.ecr.ap-southeast-1.amazonaws.com/" $.Values.accountId) $image.repository) }}{{ fail "Image account or region differs from the approved target" }}{{ end -}}
{{- if not (regexMatch "^sha256:[a-f0-9]{64}$" $image.digest) }}{{ fail "Every image needs an immutable registry digest" }}{{ end -}}
{{- end -}}
{{- range $name, $arn := .Values.secretArns -}}
{{- if not (hasPrefix (printf "arn:aws:secretsmanager:ap-southeast-1:%s:secret:/%s/application/%s-" $.Values.accountId $.Values.deploymentId $name) $arn) }}{{ fail "Secret identity differs from the approved target and role" }}{{ end -}}
{{- end -}}
{{- range $list := (list .Values.network.albCIDRs .Values.network.rdsCIDRs (list .Values.network.dnsCIDR)) -}}
{{- range $cidr := $list -}}
{{- if not (regexMatch "^(10[.]|172[.](1[6-9]|2[0-9]|3[01])[.]|192[.]168[.])" $cidr) }}{{ fail "ALB, database and DNS paths require private address ranges" }}{{ end -}}
{{- end -}}{{- end -}}
{{- range $list := (list .Values.network.apiHttpsCIDRs .Values.network.workerHttpsCIDRs) -}}
{{- range $cidr := $list -}}
{{- if regexMatch "^(0[.]|127[.]|169[.]254[.]|22[4-9][.]|2[3-5][0-9][.])" $cidr }}{{ fail "HTTPS egress cannot select loopback, link-local or reserved targets" }}{{ end -}}
{{- end -}}{{- end -}}
{{- end -}}
{{- define "opspilotCloud.labels" -}}
app.kubernetes.io/part-of: opspilot
app.kubernetes.io/instance: {{ .Release.Name | quote }}
{{- end -}}
{{- define "opspilotCloud.containerSecurity" -}}
allowPrivilegeEscalation: false
readOnlyRootFilesystem: true
capabilities:
  drop: [ALL]
{{- end -}}
