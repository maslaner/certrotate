{{- define "certrotate.name" -}}
{{- default .Chart.Name .Values.nameOverride | trunc 63 | trimSuffix "-" -}}
{{- end -}}

{{- define "certrotate.fullname" -}}
{{- if .Values.fullnameOverride -}}
{{- .Values.fullnameOverride | trunc 63 | trimSuffix "-" -}}
{{- else -}}
{{- $name := default .Chart.Name .Values.nameOverride -}}
{{- if contains $name .Release.Name -}}{{- .Release.Name | trunc 63 | trimSuffix "-" -}}
{{- else -}}{{- printf "%s-%s" .Release.Name $name | trunc 63 | trimSuffix "-" -}}{{- end -}}
{{- end -}}
{{- end -}}

{{- define "certrotate.labels" -}}
helm.sh/chart: {{ printf "%s-%s" .Chart.Name .Chart.Version | replace "+" "_" | trunc 63 | trimSuffix "-" }}
{{ include "certrotate.selectorLabels" . }}
app.kubernetes.io/version: {{ .Chart.AppVersion | quote }}
app.kubernetes.io/managed-by: {{ .Release.Service }}
{{- end -}}

{{- define "certrotate.selectorLabels" -}}
app.kubernetes.io/name: {{ include "certrotate.name" . }}
app.kubernetes.io/instance: {{ .Release.Name }}
{{- end -}}

{{- define "certrotate.serviceAccountName" -}}
{{- if .Values.serviceAccount.create -}}{{ default (include "certrotate.fullname" .) .Values.serviceAccount.name }}
{{- else -}}{{ default "default" .Values.serviceAccount.name }}{{- end -}}
{{- end -}}

{{- define "certrotate.secretName" -}}
{{- default (include "certrotate.fullname" .) .Values.secret.existingSecret -}}
{{- end -}}

{{- define "certrotate.pvcName" -}}
{{- default (include "certrotate.fullname" .) .Values.persistence.existingClaim -}}
{{- end -}}

{{/* Base64 value for a managed Secret key: explicit value, else the live value, else generated. */}}
{{- define "certrotate.secretValue" -}}
{{- $v := .value -}}
{{- if $v -}}{{ $v | b64enc }}
{{- else if and .existing (hasKey .existing .key) -}}{{ index .existing .key }}
{{- else -}}{{ .gen | b64enc }}{{- end -}}
{{- end -}}

{{- define "certrotate.secretKeyRef" -}}
secretKeyRef:
  name: {{ .name }}
  key: {{ .key }}
  {{- if .optional }}
  optional: true
  {{- end }}
{{- end -}}
