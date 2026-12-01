# NeMo Guardrails (호출 인증 끔, 모델 인증 켬)

네임스페이스 `kbl-guardrail` 에 NeMo Guardrails 를 띄운다. **NeMo 를 부를 때는 토큰이 필요 없다.**
모델(`kbl-models`)은 토큰 인증이므로, NeMo 가 모델을 부를 때(프록시형·LLM rail)는 NeMo 전용 SA 토큰을 쓴다.

| 폴더 / Argo 앱 | 담당 | 리소스 |
|---|---|---|
| `ops/guardrail/` → `kbl-ops-guardrail` (wave 1) | Ops | Namespace(`model-consumer` 라벨), NeMo 전용 SA `nemo-guardrails-sa`·토큰 Secret, `NemoGuardrails` CR |
| `ai/guardrail/` → `kbl-ai-guardrail` (wave 2) | AI팀 | 모델별 규칙 ConfigMap `nemo-pii-<모델>` (kustomize, 규칙은 공용) — [규칙](../../ai/guardrail/README.md) |
| `ops/agent/kbl-guardrail.yaml` → `kbl-ops-agent` | Ops | NeMo SA → `kbl-models` Role `model-caller` |

## 모델별 config

| config_id | ConfigMap | NeMo 가 부르는 모델 (프록시형) |
|---|---|---|
| `pii-qwen3-1-7b` (기본) | `nemo-pii-qwen3-1-7b` | `https://qwen3-1-7b-predictor.kbl-models.svc.cluster.local:8443/v1` |
| `pii-qwen3-4b-instruct` | `nemo-pii-qwen3-4b-instruct` | `https://qwen3-4b-instruct-predictor.kbl-models.svc.cluster.local:8443/v1` |

- 프록시형에서 NeMo 는 **요청의 `model` 이름을 config 의 `base_url` 로 보낸다** (테스트 클러스터 관찰). 그래서 Raw 모델마다 config 를 둔다. 규칙은 `ai/guardrail/rules/pii` 한 벌을 공유한다.
- 에이전트는 `config_id` 와 `model` 을 짝지어 보낸다. 짝이 틀리면 모델이 404 를 내는데, 응답은 **HTTP 200 + 본문 `"Internal server error"`** 이다(`guardrails.output_data` 없음).
- 체크형은 `model` 을 로그에만 쓰므로 어느 config_id 로 판정해도 결과가 같다.
- 권한·네트워크는 모델을 추가해도 바꿀 것이 없다. `model-caller` 는 kbl-models 의 모든 ISVC, `36-netpol-ingress` 는 모든 ISVC 파드 8443 이다.

## 호출 구조

```
체크형  에이전트 ─① 판정 (토큰 없음)──────▶ NeMo /v1/guardrail/checks
             ─② 추론 + ocp-app-sa 토큰─▶ [kube-rbac-proxy: isvc get] ─▶ kbl-models 모델 (8443)
             ─③ 판정 (토큰 없음)──────▶ NeMo /v1/guardrail/checks
프록시형 에이전트 ─(토큰 없음)─▶ NeMo /v1/chat/completions ─(nemo-guardrails-sa 토큰)─▶ [isvc get] ─▶ 모델
```

| 경로 | 토큰 | 권한 | 정의 |
|---|---|---|---|
| 에이전트 → NeMo | 없음 | 없음 | — |
| 에이전트 → 모델 (체크형) | `ocp-app-sa` | `kbl-models` `inferenceservices` `get` | `ops/agent/kai-agent.yaml` (2) |
| NeMo → 모델 (프록시형·LLM rail) | `nemo-guardrails-sa-token` → CR `env MAIN_MODEL_API_KEY` → 규칙 `api_key_env_var` | `kbl-models` `inferenceservices` `get` | `10-serviceaccount.yaml`, `30-nemoguardrails.yaml`, `../agent/kbl-guardrail.yaml` |

> **주의 — 프록시형이 모델 인증을 우회하는 경로가 된다.** NeMo 는 토큰 없이 받지만, 모델은 NeMo 의 SA 토큰으로 부른다.
> `kbl-guardrail` 에 NetworkPolicy 가 없고 Route 도 열려 있어, NeMo 에 닿는 누구나(클러스터 밖 포함) 프록시형 `/v1/chat/completions` 로
> `qwen3-1-7b` 응답을 받을 수 있다. 막으려면 다음 중 하나를 한다.
> - NeMo 인증을 켠다 (`30-nemoguardrails.yaml` 주석 참고)
> - `kbl-guardrail` 에 NetworkPolicy 를 두어 에이전트 네임스페이스에서만 받고, 라우터(Route)는 막는다
> - 프록시형을 쓰지 않으면 규칙 ConfigMap 에서 `models` 를 빼 NeMo 가 모델을 부르지 못하게 한다 (regex rail 만 쓸 때. LLM 판정 rail 은 쓸 수 없게 된다)

## 호출 주소
- 클러스터 안: `http://kbl-nemo-guardrails.kbl-guardrail.svc` (80)
- 클러스터 밖: `https://$(oc get route kbl-nemo-guardrails -n kbl-guardrail -o jsonpath='{.status.ingress[0].host}')` (edge, 인그레스 CA)
- 사용법(체크형·프록시형, 차단 판별 `guardrails.output_data`): 가드레일 가이드 `00-quickstart.md` 6~7장. 개발계 가이드와 같고, 체크형에서 모델을 부를 때만 `ocp-app-sa` 토큰을 붙인다

## 확인
```bash
oc get application kbl-ops-guardrail kbl-ai-guardrail -n openshift-gitops
oc get nemoguardrails,deploy,svc,route -n kbl-guardrail

oc auth can-i get inferenceservices/qwen3-1-7b -n kbl-models --as=system:serviceaccount:kbl-guardrail:nemo-guardrails-sa  # yes
oc auth can-i get inferenceservices/qwen3-1-7b -n kbl-models --as=system:serviceaccount:kbl-guardrail:default            # no

GR=https://$(oc get route kbl-nemo-guardrails -n kbl-guardrail -o jsonpath='{.status.ingress[0].host}')
curl -sk $GR/v1/guardrail/checks -H 'Content-Type: application/json' \
  -d '{"model":"qwen3-1-7b","messages":[{"role":"user","content":"주민번호 900101-1234567"}]}' | jq .status        # "blocked"

# NeMo → 모델 인증: 프록시형으로 '통과하는' 요청을 보내 모델 응답이 오는지 본다 (입력에서 막힌 요청은 모델을 부르지 않는다)
curl -sk $GR/v1/chat/completions -H 'Content-Type: application/json' \
#    모델마다 config_id 와 model 을 짝지어 확인한다
for m in qwen3-1-7b qwen3-4b-instruct; do
  curl -sk $GR/v1/chat/completions -H 'Content-Type: application/json' \
    -d '{"model":"'$m'","messages":[{"role":"user","content":"종신보험이 뭐야? 한 문장으로. /no_think"}],
         "guardrails":{"config_id":"pii-'$m'","options":{"output_vars":["triggered_input_rail","triggered_output_rail"]}}}' \
    | jq '{answer: .choices[0].message.content, blocked_by: .guardrails.output_data}'
done
```

## 운영
- **NeMo 토큰 교체**: `oc delete secret nemo-guardrails-sa-token -n kbl-guardrail` → Argo 가 다시 만든다 → `oc rollout restart deploy/kbl-nemo-guardrails -n kbl-guardrail`
- **모델 추가 (AI팀 요청)**: AI팀의 `ai/guardrail` 변경(ConfigMap `nemo-pii-<모델>`)이 머지·동기화된 뒤 `30-nemoguardrails.yaml` 의 `nemoConfigs` 에 `{name: pii-<모델>, configMaps: [nemo-pii-<모델>]}` 를 추가한다. ConfigMap 이 먼저 있어야 NeMo 가 뜬다
- 앱이 `prune: false` 라 Git 에서 지운 리소스는 남는다. 영향을 확인하고 직접 지운다
