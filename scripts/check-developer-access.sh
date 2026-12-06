#!/bin/bash
# AI 개발자(kbl-ai-developers) 권한 점검 — 관리자(ai-ops)가 impersonation 으로 실행한다 (조회만, 클러스터를 바꾸지 않는다)
# 사용: bash scripts/check-developer-access.sh [사용자, 기본 ai]
# 결과: 기대값 / 실제값 / OK|XX. XX 는 설정과 클러스터가 다르다는 뜻 (개발자권한_검증.md 6절)
# 기대값은 이 리포의 설계 기준이다: 개발자권한_검증.md 2절
set -u
USR=${1:-ai}
G=(--as="$USR" --as-group=kbl-ai-developers --as-group=system:authenticated --as-group=system:authenticated:oauth)
fail=0
c(){ local exp=$1; shift; local got; got=$(oc auth can-i "$@" "${G[@]}" 2>/dev/null | tail -1)
     local r=OK; [ "$exp" = "$got" ] || { r=XX; fail=$((fail+1)); }
     printf '%-4s %-4s %-3s %s\n' "$exp" "$got" "$r" "$*"; }
h(){ echo; echo "## $*"; }
echo "사용자: $USR (그룹 kbl-ai-developers)"; echo "기대 실제 결과 점검 항목"

h "1. 네임스페이스 조회 — kai-agent·kai-workbench·kbl-models·kbl-maas·kbl-eval·kbl-guardrail 만"
c yes list pods -n kai-agent
c yes list pods -n kai-workbench
c yes list pods -n kbl-models
c yes list pods -n kbl-maas
c yes get inferenceservices.serving.kserve.io -n kbl-models
c yes get llminferenceservices.serving.kserve.io -n kbl-maas
c yes list pods -n kbl-eval
c yes list pods -n kbl-guardrail
c yes get configmaps -n kbl-guardrail
c no  update configmaps -n kbl-guardrail
c no  get secrets -n kbl-guardrail
c no  list pods -n openshift-ingress
c no  list pods -n redhat-ods-applications
c no  get secrets -n kbl-models
c no  get secrets -n kbl-maas
c no  get secrets -n kai-agent

h "2. 워크벤치 — kai-workbench 에서만"
c yes create notebooks.kubeflow.org -n kai-workbench
c yes delete notebooks.kubeflow.org -n kai-workbench
c yes create persistentvolumeclaims -n kai-workbench
c yes create secrets -n kai-workbench
c yes get pods/log -n kai-workbench
c no  create notebooks.kubeflow.org -n kai-agent
c no  create deployments -n kai-workbench
c no  create pods -n kai-workbench
c no  create rolebindings -n kai-workbench
c no  create networkpolicies -n kai-workbench
c no  create serviceaccounts -n kai-workbench
c yes list hardwareprofiles.infrastructure.opendatahub.io -n redhat-ods-applications

h "3. 모델·플랫폼 변경 불가"
c no  patch inferenceservices.serving.kserve.io -n kbl-models
c no  patch llminferenceservices.serving.kserve.io -n kbl-maas
c no  create projectrequests.project.openshift.io
c no  create ogxservers.ogx.io -n kbl-models
c no  create pods/portforward -n kbl-models
c no  create maassubscriptions.maas.opendatahub.io -n models-as-a-service

h "4. 모니터링 — 콘솔 Observe(클러스터 범위), Perses(kbl-observability)"
# cluster-monitoring-view 는 플랫폼 Prometheus(이름 k8s)의 API 만 연다. 알림 목록은 Prometheus/Thanos 로 보고, Alertmanager API(silence)는 주지 않는다
c yes get prometheuses.monitoring.coreos.com/k8s --subresource=api -n openshift-monitoring
c no  get alertmanagers.monitoring.coreos.com/main --subresource=api -n openshift-monitoring
c yes list prometheusrules.monitoring.coreos.com -n kbl-models
c yes get persesdashboards.perses.dev -n kbl-observability
c yes get persesdatasources.perses.dev -n kbl-observability
c no  get configmaps -n kbl-observability
c yes get services/grafana-service -n grafana        # Grafana 로그인 (oauth-proxy SAR)
c no  get configmaps -n grafana

echo; [ $fail -eq 0 ] && echo "모두 OK" || echo "XX $fail 건 — 개발자권한_검증.md 6절에서 원인 확인"
