# NeMo Guardrails (인증 켜짐)

네임스페이스 `kbl-guardrail` 에 NeMo Guardrails 를 토큰 인증(`enable-auth`)으로 띄운다.
**에이전트는 공통 SA `ocp-app-sa` 의 마운트된 projected 토큰으로 NeMo 를 부른다** (권한 `ops/agent/kai-agent.yaml` (5)).
모델 호출과 같은 토큰이다. 설계와 Python 샘플: [../../에이전트_모델호출_인증.md](../../에이전트_모델호출_인증.md)
모델(`kbl-models`)도 토큰 인증이므로, NeMo 가 모델을 부를 때(프록시형·LLM rail)는 NeMo 전용 SA 토큰을 쓴다.

| 폴더 / Argo 앱 | 담당 | 리소스 |
|---|---|---|
| `ops/guardrail/` → `kbl-ops-guardrail` (wave 1) | Ops | Namespace(`model-consumer` 라벨), NeMo 전용 SA `nemo-guardrails-sa`·토큰 Secret, `NemoGuardrails` CR |
| `ops/guardrail-rules/` → `kbl-ops-guardrail-rules` (wave 2) | AI팀 | 모델별 규칙 ConfigMap `nemo-pii-<모델>` (kustomize, 규칙은 공용) — [규칙](../guardrail-rules/README.md) |
| `ops/agent/kbl-guardrail.yaml` → `kbl-ops-agent` | Ops | NeMo SA → `kbl-models` Role `model-caller` |
| `ops/agent/kai-agent.yaml` (5) → `kbl-ops-agent` | Ops | 에이전트 공통 SA `ocp-app-sa` → `kbl-guardrail` ClusterRole `view` |
| `ops/agent/kai-workbench.yaml` (4) → `kbl-ops-agent` | Ops | 워크벤치 SA 그룹 → `kbl-guardrail` ClusterRole `view` |

## 모델별 config

| config_id | ConfigMap | NeMo 가 부르는 모델 (프록시형) |
|---|---|---|
| `pii-qwen3-1-7b` (기본) | `nemo-pii-qwen3-1-7b` | `https://qwen3-1-7b-predictor.kbl-models.svc.cluster.local:8443/v1` |
| `pii-qwen3-4b-instruct` | `nemo-pii-qwen3-4b-instruct` | `https://qwen3-4b-instruct-predictor.kbl-models.svc.cluster.local:8443/v1` |

- 프록시형에서 NeMo 는 **요청의 `model` 이름을 config 의 `base_url` 로 보낸다** (테스트 클러스터 관찰). 그래서 Raw 모델마다 config 를 둔다. 규칙은 `ops/guardrail-rules/rules/pii` 한 벌을 공유한다.
- 에이전트는 `config_id` 와 `model` 을 짝지어 보낸다. 짝이 틀리면 모델이 404 를 내는데, 응답은 **HTTP 200 + 본문 `"Internal server error"`** 이다(`guardrails.output_data` 없음).
- 체크형은 `model` 을 로그에만 쓰므로 어느 config_id 로 판정해도 결과가 같다.
- 권한·네트워크는 모델을 추가해도 바꿀 것이 없다. `model-caller` 는 kbl-models 의 모든 ISVC, `36-netpol-ingress` 는 모든 ISVC 파드 8443 이다.

## 호출 구조

```
체크형  에이전트(ocp-app-sa) ─① 판정 + 토큰─▶ [kube-rbac-proxy: kbl-guardrail view] ─▶ NeMo /v1/guardrail/checks
                          ─② 추론 + 토큰─▶ [kube-rbac-proxy: isvc get] ─▶ kbl-models 모델 (8443)
                          ─③ 판정 + 토큰─▶ NeMo /v1/guardrail/checks
프록시형 에이전트(ocp-app-sa) ─토큰─▶ [view] ─▶ NeMo /v1/chat/completions ─(nemo-guardrails-sa 토큰)─▶ [isvc get] ─▶ 모델
```

| 경로 | 토큰 | 권한 | 정의 |
|---|---|---|---|
| 에이전트 → NeMo | `ocp-app-sa` 마운트 projected 토큰 (요청마다 파일에서 읽음) | `kbl-guardrail` 서비스 `view` (Enabling AI safety with Guardrails §1.2.1) | `ops/agent/kai-agent.yaml` (5) |
| 에이전트 → 모델 (체크형) | 같은 토큰 | `kbl-models` `inferenceservices` `get` | `ops/agent/kai-agent.yaml` (2) |
| NeMo → 모델 (프록시형·LLM rail) | `nemo-guardrails-sa-token` → CR `env MAIN_MODEL_API_KEY` → 규칙 `api_key_env_var` | `kbl-models` `inferenceservices` `get` | `10-serviceaccount.yaml`, `30-nemoguardrails.yaml`, `../agent/kbl-guardrail.yaml` |

- NeMo 의 kube-rbac-proxy 는 `get services`(resourceName `<CR이름>-service`)를 SubjectAccessReview 로 검사한다 (테스트 클러스터 관찰). 문서대로 `view` 를 준다.
- 네트워크: `kbl-guardrail` 에는 NetworkPolicy 가 없다. Route(reencrypt)로 클러스터 밖에서도 닿지만 토큰 인증이 막는다.
  NeMo → 모델은 Namespace 라벨 `kblife.co.kr/model-consumer` 로 `kbl-models` 8443 이 열린다.

## 에이전트가 할 일
1. 파드를 `serviceAccountName: ocp-app-sa` 로 실행한다 (SA 토큰 자동 마운트는 끄지 않는다)
2. 요청마다 `/var/run/secrets/kubernetes.io/serviceaccount/token` 을 다시 읽어 `Authorization: Bearer <토큰>` 을 보낸다.
   kubelet 이 만료 전에 파일을 새 토큰으로 바꾸므로, 시작할 때 한 번 읽어 두지 않는다. 모델 호출과 같은 토큰이다
3. 주소는 `https://kbl-nemo-guardrails.kbl-guardrail.svc` 이고 `…/serviceaccount/service-ca.crt` 로 TLS 를 검증한다.
4. 프록시형은 `model` 과 `config_id`(`pii-<모델>`)를 짝지어 보낸다. 차단 판별은 `guardrails.output_data` 로 한다.

## 호출 주소
- 클러스터 안: `https://kbl-nemo-guardrails.kbl-guardrail.svc` (443, service CA)
- 클러스터 밖: `https://$(oc get route kbl-nemo-guardrails -n kbl-guardrail -o jsonpath='{.status.ingress[0].host}')` (reencrypt, 인그레스 CA)
- 사용법(체크형·프록시형, 차단 판별): 가드레일 가이드 `00-quickstart-prd.md`

## 확인
```bash
oc get application kbl-ops-guardrail kbl-ops-guardrail-rules -n openshift-gitops
oc get nemoguardrails,deploy,svc,route -n kbl-guardrail

AGENT=system:serviceaccount:kai-agent:ocp-app-sa
oc auth can-i get services/kbl-nemo-guardrails-service -n kbl-guardrail --as=$AGENT                                      # yes
oc auth can-i get services/kbl-nemo-guardrails-service -n kbl-guardrail --as=system:serviceaccount:kai-agent:default    # no
oc auth can-i get inferenceservices/qwen3-1-7b -n kbl-models --as=system:serviceaccount:kbl-guardrail:nemo-guardrails-sa  # yes

GR=https://$(oc get route kbl-nemo-guardrails -n kbl-guardrail -o jsonpath='{.status.ingress[0].host}')
TOKEN=$(oc create token ocp-app-sa -n kai-agent --duration=10m)   # Ops 확인용 단기 토큰. 에이전트는 파드에 마운트된 토큰을 쓴다
curl -sk -o /dev/null -w '%{http_code}\n' $GR/v1/guardrail/checks -H 'Content-Type: application/json' -d '{}'    # 401 (토큰 없음)
curl -sk $GR/v1/guardrail/checks -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
  -d '{"model":"qwen3-1-7b","messages":[{"role":"user","content":"주민번호 900101-1234567"}]}' | jq .status        # "blocked"

# NeMo → 모델 인증: 프록시형으로 '통과하는' 요청을 모델마다 보내 응답이 오는지 본다 (입력에서 막힌 요청은 모델을 부르지 않는다)
for m in qwen3-1-7b qwen3-4b-instruct; do
  curl -sk $GR/v1/chat/completions -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' \
    -d '{"model":"'$m'","messages":[{"role":"user","content":"종신보험이 뭐야? 한 문장으로. /no_think"}],
         "guardrails":{"config_id":"pii-'$m'","options":{"output_vars":["triggered_input_rail","triggered_output_rail"]}}}' \
    | jq '{answer: .choices[0].message.content, blocked_by: .guardrails.output_data}'
done
```

## 주의: 이미 있는 CR 에 인증을 켤 때 (Service·Route 재생성 필요)
테스트 클러스터에서 확인한 내용이다(2026-12-01, RHOAI 3.5). 인증 없이 만든 CR 에 `enable-auth: 'true'` 를 추가하면 결과가 반쪽만 바뀐다.
- **바뀌는 것**: operator 가 Deployment 에 kube-rbac-proxy(8443)를 붙인다.
- **안 바뀌는 것**: 기존 Service(`80 → 8000`, NeMo 직결)와 Route(edge)는 그대로 남는다.
  → **Route·Service 로 들어온 요청이 프록시를 건너뛰어 토큰 없이도 200 이 된다.**

확인과 조치:
```bash
oc get svc kbl-nemo-guardrails -n kbl-guardrail -o jsonpath='{.spec.ports[0].port}->{.spec.ports[0].targetPort}{"\n"}'   # 443->8443 이어야 한다
oc get route kbl-nemo-guardrails -n kbl-guardrail -o jsonpath='{.spec.tls.termination}{"\n"}'                         # reencrypt 여야 한다
# 80->8000 / edge 이면 operator 소유 리소스(ownerReference NemoGuardrails, Git 에 없음)를 지워 다시 만들게 한다 (잠시 호출 중단)
oc delete svc,route kbl-nemo-guardrails -n kbl-guardrail
```
- 처음부터 인증을 켜고 만든 CR(model-hub 의 `kbl-nemo-guardrails`)은 `443 → 8443`, reencrypt 로 만들어졌다.
- 테스트 클러스터 확인(2026-12-02): 지우면 operator 가 10초 안에 `443 → 8443`, `reencrypt` 로 다시 만든다. Route 로 토큰 없음 401, `ocp-app-sa` 200, `kai-agent/default` 403
- 프록시 자체는 정상이다. 파드 안에서 `https://localhost:8443` 으로 부르면 토큰 없음 401, `ocp-app-sa` 200, `kai-agent/default` 403 이었다.

## 운영
- **NeMo 토큰 교체**: `oc delete secret nemo-guardrails-sa-token -n kbl-guardrail` → Argo 가 다시 만든다 → `oc rollout restart deploy/kbl-nemo-guardrails -n kbl-guardrail`
- **모델 추가 (AI팀 요청)**: AI팀의 `ops/guardrail-rules` 변경(ConfigMap `nemo-pii-<모델>`)이 머지·동기화된 뒤 `30-nemoguardrails.yaml` 의 `nemoConfigs` 에 `{name: pii-<모델>, configMaps: [nemo-pii-<모델>]}` 를 추가한다. ConfigMap 이 먼저 있어야 NeMo 가 뜬다
- **호출자 추가**: 에이전트 공통 SA 를 쓰면 할 일이 없다. 다른 SA 가 필요하면 `../agent/<ns>.yaml` 에 `kbl-guardrail` view RoleBinding 을 넣는다
- 앱이 `prune: false` 라 Git 에서 지운 리소스는 남는다. 영향을 확인하고 직접 지운다
