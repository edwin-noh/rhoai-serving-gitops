# 가드레일 규칙 (NeMo Guardrails)

> Ops 가 관리합니다 (예전 `ai/guardrail`). AI팀은 조회·변경 요청만 합니다.

Argo CD 앱 `kbl-ops-guardrail-rules` 이 이 폴더를 kustomize 로 빌드해 네임스페이스 `kbl-guardrail` 에 **모델별 ConfigMap** 을 만듭니다.
NeMo 서버(`NemoGuardrails` CR)와 NeMo 가 모델을 부를 때 쓰는 토큰은 Ops팀이 관리합니다 ([../../ops/guardrail/](../../ops/guardrail/README.md)).

```
ops/guardrail-rules/
├── kustomization.yaml       모델 하나 = configMapGenerator 항목 하나 (nemo-pii-<모델>)
├── rules/pii/config.yaml    PII 규칙 (모든 모델 공용) ← 보통 이것만 고친다
├── rules/pii/rails.co       거절 문구 (공용)
└── models/<모델>.yaml       NeMo 가 부를 모델 주소 (모델별)
```

| ConfigMap | config_id | 모델 (`ops/models/raw`) |
|---|---|---|
| `nemo-pii-qwen3-1-7b` | `pii-qwen3-1-7b` (기본) | `qwen3-1-7b` |
| `nemo-pii-qwen3-4b-instruct` | `pii-qwen3-4b-instruct` | `qwen3-4b-instruct` |

## 왜 모델마다 ConfigMap 인가
- 프록시형(`/v1/chat/completions`)에서 NeMo 는 **요청의 `model` 이름을 config 의 `base_url` 로 그대로 보낸다** (테스트 클러스터 관찰).
  Raw 모델은 predictor 주소(`https://<모델>-predictor.kbl-models.svc.cluster.local:8443/v1`)가 모델마다 달라서 모델마다 config 가 필요하다.
- NeMo operator 는 config 하나에 ConfigMap 을 하나만 받는다. 그래서 공용 규칙 파일과 모델 파일을 ConfigMap 하나에 합친다. NeMo 는 config 디렉터리의 yaml 을 병합해 읽는다.
- 체크형(`/v1/guardrail/checks`)은 `model` 을 로그에만 쓴다(*Enabling AI safety with Guardrails* §1.5). 모든 config 의 규칙이 같으므로 어느 config_id 로 판정해도 결과가 같다.

## 할 일별 수정 위치
| 할 일 | 고칠 곳 | Ops 요청 |
|---|---|---|
| 규칙 변경 (정규식, flows, 거절 문구) | `rules/pii/` | 없음. 머지하면 모든 모델에 적용된다 |
| 모델 추가 | `models/<모델>.yaml` 추가 + `kustomization.yaml` 에 generator 항목 추가 (주석 템플릿) | CR `nemoConfigs` 에 `pii-<모델>` 등록 |
| 모델 제거 | Ops 가 CR 에서 먼저 뺀 뒤 generator 항목과 모델 파일을 지운다 | CR 에서 제거, ConfigMap 직접 삭제(앱이 `prune: false`) |
| 모델마다 다른 규칙 | `rules/<이름>/` 를 새로 만들고 그 모델의 generator 항목이 그 규칙을 가리키게 한다 | 없음 (config_id 는 그대로) |

## 규칙 (리뷰에서 확인)
- ConfigMap 은 `kustomization.yaml` 의 `configMapGenerator` 로만 만든다. 이름은 `nemo-pii-<모델>`(또는 `nemo-rules-*`)이다. 네임스페이스는 `kustomization.yaml` 이 `kbl-guardrail` 로 고정한다.
- **`kbl-nemo-guardrails-` 로 시작하는 이름은 쓰지 않는다.** operator 가 만드는 ConfigMap(CA 번들 등)이라 Argo CD 가 덮어쓰게 된다.
- `resources:` 에 다른 리소스나 다른 네임스페이스를 넣지 않는다. AppProject `kbl-ops` 는 모든 네임스페이스·리소스를 허용하므로(`kbl-models` 에는 모델 인증 프록시 설정 `<isvc>-kube-rbac-proxy-sar-config` 가 있다) 리뷰에서 막는다.
- ConfigMap 은 이 폴더에만 둔다 (`raw/`, `maas/` 에는 두지 않는다).
- `models/<모델>.yaml`
  - `model` 은 `ops/models/raw/<모델>.yaml` 의 `metadata.name` 이다. 런타임이 `--served-model-name={{.Name}}` 이다.
  - `base_url` 은 `kbl-models` 의 토큰 인증 모델(8443)만 쓴다. NeMo SA 는 `kbl-models` 의 Role `model-caller` 만 갖는다.
  - `api_key_env_var: MAIN_MODEL_API_KEY` 는 CR `spec.env` 와 같아야 하므로 바꾸지 않는다.
- 토큰·API 키 값(`parameters.api_key`)은 쓰지 않는다 (§1.2.2.1).

## 에이전트가 부를 때
- **프록시형은 `config_id` 와 `model` 을 짝지어 보낸다**: `{"model": "qwen3-4b-instruct", "guardrails": {"config_id": "pii-qwen3-4b-instruct", ...}}`
  - 짝이 틀리거나 `config_id` 를 생략하고 다른 모델을 부르면, NeMo 가 엉뚱한 주소로 보내 모델이 404 를 낸다.
    그런데 응답은 **HTTP 200 + 본문 `"Internal server error"`** 로 온다(`guardrails` 에 `output_data` 가 없다). 에이전트는 이를 실패로 처리한다.
- 차단 판별은 요청의 `options.output_vars` 와 응답의 `guardrails.output_data` 로 한다 (가드레일 가이드 `00-quickstart.md` 6장).

## 반영과 확인
1. 로컬에서 `oc kustomize ops/guardrail-rules` 로 생성 결과를 확인하고 PR 을 올린다. 리뷰를 받아 머지하면 `kbl-ops-guardrail-rules` 이 동기화한다.
2. ConfigMap 이 바뀌면 operator 가 NeMo 파드를 다시 띄운다. 그동안 호출이 잠시 실패할 수 있다.
3. 확인 (NeMo 는 토큰 인증이다. `ocp-app-sa` 로 도는 에이전트 파드나 `kai-workbench` 워크벤치에서 — `TOKEN=$(cat $SA/token)` — 또는 Ops 에 요청):
   ```bash
   SA=/var/run/secrets/kubernetes.io/serviceaccount
   curl -s https://kbl-nemo-guardrails.kbl-guardrail.svc/v1/guardrail/checks --cacert $SA/service-ca.crt \
     -H "Authorization: Bearer $(cat $SA/token)" -H 'Content-Type: application/json' \
     -d '{"model":"qwen3-4b-instruct","guardrails":{"config_id":"pii-qwen3-4b-instruct"},"messages":[{"role":"user","content":"주민번호 900101-1234567"}]}' | jq .status
   # "blocked"
   ```
