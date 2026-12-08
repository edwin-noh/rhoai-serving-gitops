# GitOps 런북 (ai-ops)

클러스터 변경 시 어떤 파일을 고쳐야 하는지 케이스별로 정리한 가이드

- 저장소는 운영팀(`kbl-ai-ops/cluster admin`)만 커밋한다. AI팀은 조회·요청
- 클러스터 반영은 Argo CD를 통해 반영
- 예외(직접 `oc` 로 하는 것)는 이 문서에 **[직접]** 으로 표시했다.

---

## 0. 공통

### 0.1 Argo CD 앱과 동기화 방식
| 앱 | wave | 경로 | 동기화 | prune | 비고 |
|---|---|---|---|---|---|
| `kbl-root` | — | `gitops/apps/` | 자동, selfHeal | 끔 | 앱 목록 (app-of-apps) |
| `kbl-ops-platform` | 0 | `platform/` | **수동 Sync** | 끔 | 클러스터 범위(Group·ClusterRole·HardwareProfile) |
| `kbl-ops-mig` | 0 | `mig/` | **수동 Sync** | — | MIG 설정 및 MIG profile |
| `kbl-ops-kbl-models` | 1 | `ops/kbl-models/` (하위 폴더 포함) | 자동, selfHeal | **끔** | 네임스페이스·NP·RBAC·런타임·Route |
| `kbl-ops-kbl-maas` | 1 | `kbl-maas/` (하위 폴더 포함) | 자동, selfHeal | **끔** | 네임스페이스·NP·RBAC·런타임·MaaSModelRef |
| `kbl-ops-agent` | 1 | `ops/agent/` | 자동, selfHeal | **끔** | 모델 호출자 등록(kai-agent·kai-workbench·kbl-eval·kbl-guardrail). SSA |
| `kbl-ops-guardrail` | 1 | `ops/guardrail/` | 자동, selfHeal | **끔** | NeMo CR·NeMo SA·토큰 |
| `kbl-ops-models-raw` | 2 | `ops/models/raw/` | 자동, selfHeal | **켬** | Raw ISVC. **파일 삭제 = 모델 삭제** |
| `kbl-ops-models-maas` | 2 | `ops/models/maas/` | 자동, selfHeal | **켬** | LLMInferenceService. **파일 삭제 = 모델 삭제** |
| `kbl-ops-guardrail-rules` | 2 | `ops/guardrail-rules/` (kustomize) | 자동, selfHeal | 끔 | 가드레일 규칙 ConfigMap |
| `kbl-ops-maas-policy` | 3 | `ops/maas-policy/` | 자동, selfHeal | **켬** | MaaSAuthPolicy·MaaSSubscription. 파일 삭제 = 정책 삭제 |
| (AppProject) | — | `ops/gitops/appprojects.yaml` | **Argo 가 관리하지 않음** | — | **[직접]** `oc apply -f` |

### 0.2 기본 반영 절차
```bash
# 1) 수정 → 문법 확인
oc apply --dry-run=client -f <파일>          # 로그인돼 있으면 --dry-run=server 가 더 정확
oc kustomize ops/guardrail-rules >/dev/null  # 가드레일 규칙을 고쳤을 때
uv run scripts/model-catalog.py --check      # Raw 모델을 고쳤을 때 (다르면 uv run scripts/model-catalog.py)
# 2) 커밋·푸시
git add -A && git commit -m "<무엇을 왜>" && git push
# 3) 반영
#    자동 앱: 약 3분 안에 반영. 급하면 Argo UI → 앱 → Refresh (또는 Hard Refresh)
#    수동 앱(kbl-ops-platform, kbl-ops-mig): Argo UI → 앱 → Sync
# 4) 확인
oc get application -n openshift-gitops -o custom-columns=NAME:.metadata.name,SYNC:.status.sync.status,HEALTH:.status.health.status
```

### 0.3 리소스를 지울 때 (prune 끔 앱)
prune 이 꺼진 앱은 **Git 에서 파일을 지워도 클러스터 리소스가 남는다**. 커밋 후 Argo UI 에서 그 리소스를 Delete 하거나 **[직접]** `oc delete` 한다.
남은 리소스는 앱 화면에 OrphanedResource(또는 OutOfSync "requires pruning")로 보인다.

| prune 끔 (직접 삭제) | prune 켬 (자동 삭제) |
|---|---|
| `kbl-ops-platform`, `kbl-ops-kbl-models`, `kbl-ops-kbl-maas`, `kbl-ops-agent`, `kbl-ops-guardrail`, `kbl-ops-guardrail-rules`, `kbl-root` | `kbl-ops-models-raw`, `kbl-ops-models-maas`, `kbl-ops-maas-policy` |

- prune 켬 앱에서 **폴더의 마지막 파일**을 지우면 Argo 가 자동 삭제를 거부한다("auto-sync will wipe out all resources") → 수동 Sync(Prune 체크)
- Application 자체를 지울 때: 이 리포의 Application 에는 finalizer 가 없어 **앱을 지워도 하위 리소스는 남는다** (지우려면 리소스를 먼저 지운다)

### 0.4 롤백
```bash
git revert <커밋>      # 되돌림 커밋을 만들어 push → 앱이 이전 상태로 맞춘다
```
prune 끔 앱에서 "추가"를 되돌린 경우 추가됐던 리소스는 0.3 처럼 직접 지운다.

### 0.5 긴급 조치
- 긴급히 `oc` 로 바꾼 값은 selfHeal 이 몇 분 안에 Git 값으로 되돌린다. 그 사이 같은 내용을 Git 에 커밋한다
- 되돌려지면 안 되는 긴급 조치가 필요하면 Argo UI 에서 그 앱의 Auto-Sync 를 잠시 끄고, 조치 후 Git 에 반영하고 다시 켠다

---

## 1. 인증 설정

| 케이스 | 고칠 파일 | 앱 / Sync | 비고·확인 |
|---|---|---|---|
| Raw 모델 토큰 인증 켜기/유지 | `ops/models/raw/<모델>.yaml`: annotation `security.opendatahub.io/enable-auth: "true"`, `automountServiceAccountToken: true`, `serviceAccountName: model-serving` | `kbl-ops-models-raw` 자동 | 파드 재기동. 프록시 SA 권한은 `ops/platform/rbac-model-serving-auth.yaml`(auth-delegator) |
| Raw 모델 인증 끄기 (정책 예외) | 같은 파일: `enable-auth: "false"` + 라벨 **`kblife.co.kr/auth: disabled`** (한 커밋) + `automountServiceAccountToken: false` | `kbl-ops-models-raw` 자동 | 라벨이 있어야 NP `allow-model-ingress-no-auth` 가 8080 을 연다. 되돌릴 때 라벨도 뺀다 |
| 에이전트 호출자 등록 (Raw 모델·NeMo) | `ops/agent/<ns>.yaml` 신설 (`kai-agent.yaml` 복사): ns 라벨 `kblife.co.kr/model-consumer`, `caller-<ns>`(kbl-models), `guardrail-caller-<ns>`(kbl-guardrail) | `kbl-ops-agent` 자동 | 전제: 에이전트팀이 SA(`ocp-app-sa`) 생성. 토큰은 파드 마운트 projected 토큰 (요청마다 파일을 읽는다) |
| 에이전트 토큰 만료 시간 지정 | 에이전트 Deployment(에이전트팀 리포)의 projected 볼륨 `expirationSeconds` (최소 600) | — | **모델 ISVC 에 넣지 않는다.** `audience` 비움. 예: `examples/agent-client.yaml` 주석 |
| 호출자 해지 | `ops/agent/<ns>.yaml` 삭제 | `kbl-ops-agent` 자동, prune 끔 | **[직접]** `oc delete rolebinding caller-<ns> -n kbl-models; oc delete rolebinding guardrail-caller-<ns> -n kbl-guardrail; oc label ns <ns> kblife.co.kr/model-consumer-` → 즉시 403 |
| 워크벤치에서 모델·NeMo 호출 | `ops/agent/kai-workbench.yaml` (그룹 `system:serviceaccounts:kai-workbench`) | `kbl-ops-agent` 자동 | 노트북 SA 의 마운트 토큰 |
| NeMo 인증 (CR) | `ops/guardrail/30-nemoguardrails.yaml` annotation `security.opendatahub.io/enable-auth: 'true'` | `kbl-ops-guardrail` 자동 | **인증 없이 만든 CR 에 나중에 켜면** Service(80→8000)·Route(edge)가 남아 우회된다 → **[직접]** `oc delete svc,route kbl-nemo-guardrails -n kbl-guardrail` (operator 가 443→8443·reencrypt 로 재생성, 테스트 클러스터 확인) |
| NeMo → 모델 토큰 교체 | — | — | **[직접]** `oc delete secret nemo-guardrails-sa-token -n kbl-guardrail` → Argo 재생성 → `oc rollout restart deploy/kbl-nemo-guardrails -n kbl-guardrail` |
| 외부(클러스터 밖) Raw 호출 토큰 | `ops/kbl-models/routes/<모델>.yaml` 에 Route 와 함께: SA `ext-<클라이언트>` + 모델 단위 Role `model-caller-<모델>`(`resourceNames`) + RoleBinding (+ 장기 토큰이면 Secret `ext-<클라이언트>-token`, `kubernetes.io/service-account-token`). 예: `routes/qwen3-1-7b.yaml` 의 `ext-sample` | `kbl-ops-kbl-models` 자동, prune 끔 | 장기: **[직접]** `oc get secret ext-<클라이언트>-token -n kbl-models -o jsonpath='{.data.token}' \| base64 -d` → 안전한 경로로 전달. 교체 = Secret 삭제(Argo 재발급, 옛 토큰 즉시 무효). 기한: `oc create token ext-<클라이언트> -n kbl-models --duration=<기간>`. 회수: 파일에서 삭제 + `oc delete` |
| MaaS API 키 | (Git 아님) 사용자가 Gen AI studio → API keys 에서 발급 | — | 발급 가능 = MaaSSubscription owner 그룹 멤버. 만료 상한 `MaasTenantConfig spec.apiKeys.maxExpirationDays` 는 openshift-cluster-gitops 리포 |

확인:
```bash
oc auth can-i get inferenceservices/<모델> -n kbl-models --as=system:serviceaccount:<ns>:<SA>                 # yes
oc auth can-i get services/kbl-nemo-guardrails-service -n kbl-guardrail --as=system:serviceaccount:<ns>:<SA>  # yes
oc get svc,route kbl-nemo-guardrails -n kbl-guardrail     # 443->8443, reencrypt
```

---

## 2. 권한 설정

| 케이스 | 고칠 파일 | 앱 / Sync | 비고·확인 |
|---|---|---|---|
| 사용자 추가·삭제 (테스트 클러스터) | `ops/platform/groups.yaml` | `kbl-ops-platform` **수동** | KB Life 는 AD 그룹 동기화 (이 파일 대신) |
| 개발자 네임스페이스 조회(view) | `ops/kbl-models/40-rbac-ai.yaml`, `ops/kbl-maas/40-rbac.yaml`, `ops/guardrail/40-rbac-ai.yaml`, `ops/agent/kai-agent.yaml`·`kai-workbench.yaml`·`kbl-eval.yaml` 의 `kbl-ai-developers-view` | 각 앱 자동 | 새 네임스페이스는 그 등록 파일에 RoleBinding 추가 |
| 워크벤치 롤 내용 | `ops/platform/rbac-ai.yaml` (ClusterRole `kbl-ai-workbench`) | `kbl-ops-platform` **수동** | 워크벤치 롤은 그 ns 의 **모든 Secret** 을 읽는다 → 앱 ns 에는 주지 않는다 |
| 워크벤치 허용 네임스페이스 | `ops/agent/kai-workbench.yaml` (RoleBinding `kbl-ai-workbench`) | `kbl-ops-agent` 자동 | |
| 모니터링 (콘솔 Observe, Perses) | `ops/platform/rbac-ai-monitoring.yaml` | `kbl-ops-platform` **수동** | `cluster-monitoring-view`, `monitoring-rules-view`, `kbl-observability` Perses 조회. kbl-observability 가 없는 클러스터에서는 sync 실패 |
| HardwareProfile 조회 | `ops/platform/rbac-ai.yaml` | `kbl-ops-platform` **수동** | 워크벤치 생성 화면에 필요 |
| 프로젝트 생성 권한 | `ops/platform/rbac-self-provisioner.yaml` | `kbl-ops-platform` **수동** | `autoupdate: "false"` 유지 (빼면 모든 사용자로 복귀) |
| 모델 호출 권한 (사람이 아닌 SA) | 1장 "호출자 등록" | | |
| Argo CD UI 권한 | `ops/gitops/appprojects.yaml` (`kbl-ops` roles: `ops`, `developers`) | **[직접]** `oc apply -f ops/gitops/appprojects.yaml` | 개발자 조회 대상 앱을 추가하면 `developers` 정책에도 앱 이름 추가 |
| MaaS 모델 사용 권한 | `ops/maas-policy/authpolicy-*.yaml`(인가), `subscription-*.yaml`(토큰 한도·키 발급) | `kbl-ops-maas-policy` 자동, prune 켬 | 그룹에서 사용자를 빼도 기존 키는 유효 → 키 폐기 필요. 구독 삭제 시 그 구독 키 모두 무효 |
| RHOAI 대시보드 접근 그룹 | (이 리포 아님) RHOAI Auth CR `adminGroups`/`allowedGroups` | openshift-cluster-gitops | |
| 그룹 삭제 | `groups.yaml` 에서 삭제 + 모든 subject 에서 제거 | `kbl-ops-platform` 수동 + 각 앱 | **[직접]** `oc delete group <그룹>` (prune 끔) |

확인:
```bash
U="--as=<사용자> --as-group=kbl-ai-developers"
oc auth can-i list pods -n kbl-models $U                         # yes
oc auth can-i get secrets -n kai-agent $U                        # no
oc auth can-i create notebooks.kubeflow.org -n kai-workbench $U  # yes
oc auth can-i create projectrequests $U                          # no
```

---

## 3. 네트워크 정책 설정

| 케이스 | 고칠 파일 | 앱 / Sync | 비고 |
|---|---|---|---|
| Raw 모델 기본 격리 | `ops/kbl-models/34-netpol-default-deny.yaml`, `35-netpol-egress.yaml`, `36-netpol-ingress.yaml` | `kbl-ops-kbl-models` 자동 | 35 의 API 서버 CIDR 은 사이트 값(machineNetwork) |
| 모델 호출 허용 네임스페이스 | 그 ns 의 등록 파일 `ops/agent/<ns>.yaml` 의 Namespace 라벨 `kblife.co.kr/model-consumer: "true"` | `kbl-ops-agent` 자동 | 36 이 이 라벨 ns 의 8443 을 받는다 |
| 인증을 끈 모델의 8080 | ISVC 라벨 `kblife.co.kr/auth: disabled` (1장) | `kbl-ops-models-raw` 자동 | NP `allow-model-ingress-no-auth` (36 파일) |
| 모델이 다른 ns 서비스 호출 (egress) | `ops/kbl-models/network/allow-<ns>-<대상>.yaml` 신설 | `kbl-ops-kbl-models` 자동 | 예: `allow-rag-system-vector-db.yaml` |
| Raw 모델 외부 공개 | `ops/kbl-models/routes/<모델>.yaml` 신설 (reencrypt → 8443) | `kbl-ops-kbl-models` 자동 | router 허용은 36 에 있음. 출발지 제한은 Route annotation `haproxy.router.openshift.io/ip_whitelist` (앞단 LB SNAT 이면 효과 없음). ISVC 라벨 `networking.kserve.io/visibility` 는 쓰지 않는다 |
| MaaS 네임스페이스 격리 | `ops/kbl-maas/34~36-netpol-*.yaml` | `kbl-ops-kbl-maas` 자동 | 36 은 gateway(openshift-ingress)·같은 ns·모니터링만 |
| 임시 전체 허용 (장애 분석) | `ops/kbl-models/network/temp-allow-all.yaml` (`podSelector: {}` + `ingress: [{}]`) | `kbl-ops-kbl-models` 자동 | 기한을 정한다. 끝나면 파일 삭제 + **[직접]** `oc delete networkpolicy temp-allow-all -n kbl-models` |
| NP 삭제 | 파일 삭제 | prune 끔 | **[직접]** `oc delete networkpolicy <이름> -n <ns>` |

확인:
```bash
oc get networkpolicy -n kbl-models
oc describe networkpolicy allow-model-ingress -n kbl-models
# 호출 테스트: 등록 ns 의 파드에서 8443(토큰) → 200, 8080 → 타임아웃(인증 모델)
```
- NP 는 허용의 합집합이다. 정책 하나를 지워도 다른 정책이 같은 파드를 선택하면 계속 막힌다.

---

## 4. Raw 모델 설정 변경 (`kbl-models`)

| 케이스 | 고칠 파일 | 앱 / Sync | 모델에 일어나는 일 |
|---|---|---|---|
| 모델 추가 | `ops/models/raw/<모델>.yaml` 신설 (규칙: [ops/models/README.md](ops/models/README.md)) + `uv run scripts/model-catalog.py` | `kbl-ops-models-raw` 자동 | 파드 생성. 호출 권한·네트워크는 할 일 없음 |
| 파라미터 변경 (`args`, `env`, `resources`) | 같은 파일 | 자동 | **파드 재기동** (`Recreate` → 로딩 동안 호출 불가) |
| 모델 이미지 변경 | `storageUri`(digest) | 자동 | 파드 재기동 |
| 일시 정지 / 재개 | annotation `serving.kserve.io/stop: "true"` 추가 / 삭제 | 자동 | 파드만 내림 (ISVC 유지). 대시보드에서 Stop 하면 Git 에 없는 annotation 이 붙는다 → Git 에도 반영 |
| 모델 삭제 | 파일 삭제 + 카탈로그 재생성 | 자동, **prune 켬** | ISVC 삭제. 마지막 파일이면 수동 Sync |
| 새 vLLM 버전 | `ops/kbl-models/runtimes/vllm-<등급>-<버전>.yaml` **신설** → 모델의 `runtime` 변경 | `kbl-ops-kbl-models` 자동 → `kbl-ops-models-raw` 자동 | 기존 런타임 **수정 금지** (그 런타임을 쓰는 모델 전부 재기동). 안 쓰는 런타임 삭제는 prune 끔 → **[직접]** |
| GPU 프로파일 | `ops/platform/hardwareprofile-gpu*.yaml` (통 GPU), `ops/mig/30-hardwareprofile-mig.yaml` (MIG) | `kbl-ops-platform` **수동** / `kbl-ops-mig` 수동 | 모델은 annotation `opendatahub.io/hardware-profile-name` 으로 선택 |
| GPU quota | `ops/kbl-models/10-resourcequota.yaml` (+ MIG 는 `ops/mig/40-resourcequota-mig.yaml`) | 자동 / mig 수동 | 넘으면 파드 Pending |
| 외부 공개 | 3장 "Raw 모델 외부 공개" | | |

확인:
```bash
oc get isvc -n kbl-models
oc get pods -n kbl-models -l serving.kserve.io/inferenceservice=<모델>
oc logs -n kbl-models deploy/<모델>-predictor -c kserve-container --tail=20
```

---

## 5. MaaS 설정 변경 (`kbl-maas`)

| 케이스 | 고칠 파일 | 앱 / Sync | 비고 |
|---|---|---|---|
| MaaS 모델 추가 | ① `ops/models/maas/<모델>.yaml` (LLMInferenceService) ② `ops/kbl-maas/maas/<모델>.yaml` (MaaSModelRef) ③ `ops/maas-policy/` 의 AuthPolicy·Subscription `modelRefs` 에 추가 | ① `kbl-ops-models-maas` ② `kbl-ops-kbl-maas` ③ `kbl-ops-maas-policy` (모두 자동) | 한 커밋. sync-wave 순서(1→2→3)로 반영 |
| 파라미터 변경 | `ops/models/maas/<모델>.yaml` env `VLLM_ADDITIONAL_ARGS`, `resources`, `replicas` | `kbl-ops-models-maas` 자동 | vLLM 파드 교체 |
| 일시 정지 | `spec.replicas: 0` (또는 annotation `serving.kserve.io/stop: "true"`) | 자동 | |
| MaaS 모델 삭제 | ③ → ② → ① 순서로 제거 (한 커밋 가능) | ①③ prune 켬, ② prune 끔 | ② MaaSModelRef 는 **[직접]** `oc delete maasmodelref <이름> -n kbl-maas` |
| 토큰 한도 변경 | `ops/maas-policy/subscription-*.yaml` `tokenRateLimits` | `kbl-ops-maas-policy` 자동 | |
| 사용 그룹 추가 | `authpolicy-*.yaml`(인가) **와** `subscription-*.yaml`(한도) 둘 다 | 자동 | 하나만 있으면 403/429 |
| 사용자 접근 회수 | 그룹에서 제거 + 그 사용자 키 폐기(대시보드 Gen AI studio → API keys) | | 키는 발급 시점 그룹을 기억한다 |
| vLLM 런타임 | `ops/kbl-maas/runtimes/vllm-<등급>-<버전>.yaml` 신설 → 모델 `baseRefs` 변경 | `kbl-ops-kbl-maas` → `kbl-ops-models-maas` | 기존 런타임 수정 금지 |
| 키 만료 상한·테넌트 설정 | (이 리포 아님) `MaasTenantConfig` — openshift-cluster-gitops | | 이 리포의 `ops/maas-policy/maastenantconfig.yaml` 은 비활성 사본 |
| MaaS 외부 접근 차단 | (이 리포 아님) Route `maas-gateway-route` annotation `haproxy.router.openshift.io/ip_whitelist` — openshift-cluster-gitops | | Route 삭제는 대시보드 키 관리가 깨져 안 된다. 절차·검증: [maas 외부접근 차단.md](maas%20외부접근%20차단.md) |
| MaaS 503 (`wasm_fail_stream`) | — | **[직접]** gateway 파드 재시작 | 노드 재시작 후 gateway 가 wasm 모듈을 못 받은 경우. [maas 외부접근 차단.md](maas%20외부접근%20차단.md) 7절 |

확인:
```bash
oc get llminferenceservice,pods -n kbl-maas
oc get maasmodelref -n kbl-maas; oc get maasauthpolicy,maassubscription -n models-as-a-service
curl -sk https://maas.<apps 도메인>/v1/models -H "Authorization: Bearer $MAAS_KEY" | jq -r '.data[].id'
```
- 알려진 문제: 고객 환경에서 MaaS 비스트리밍 응답이 간헐적으로 빈 본문 (`../issues/KB라이프-MaaS-비스트리밍-빈응답-분석.md`). 수정 전까지 클라이언트는 스트리밍.

---

## 6. MIG 설정

절차 전체: [ops/mig/README.md](ops/mig/README.md), [ops/mig/mig적용방법.md](ops/mig/mig적용방법.md), 적용 전후 점검: [ops/mig/B300적용점검.md](ops/mig/B300적용점검.md).
**MIG 변경은 노드 유지보수 작업이다** (GPU 재분할, 해당 노드 GPU 워크로드 중단, 재부팅 가능).

| 단계 | 고칠 파일 | 앱 / Sync |
|---|---|---|
| 0. 활성화 (최초 1회) | `ops/gitops/apps/05-kbl-ops-mig.yaml` 주석 해제 (`ServerSideApply=true` 도 같이), `20-node-labels.yaml` 노드 이름을 실제 값으로 | `kbl-root` 가 앱 생성 (Sync 는 안 함) |
| 1. 영향 모델 내리기 | `ops/models/raw/*` `serving.kserve.io/stop: "true"` / `ops/models/maas/*` `replicas: 0` | 자동 |
| 2. MIG 전략·구성 | `00-clusterpolicy-mig-mixed.yaml`(ClusterPolicy MIG 필드만 SSA), `10-mig-config.yaml`(새 구성은 **새 이름**으로 추가) | `kbl-ops-mig` **수동** |
| 3. 노드에 구성 적용 | `20-node-labels.yaml` 라벨 `nvidia.com/mig.config=<구성>` | `kbl-ops-mig` **수동** → mig-manager 재분할 |
| 4. 소비 쪽 맞추기 | `30-hardwareprofile-mig.yaml`, `40-resourcequota-mig.yaml`, 모델 `resources` 를 `nvidia.com/mig-<프로파일>` 로 | `kbl-ops-mig` 수동, 모델 앱 자동 |
| 5. 모델 다시 올리기 | 1 을 되돌림 | 자동 |
| 롤백 | `20-node-labels.yaml` 라벨을 이전 구성(또는 `all-disabled`) | `kbl-ops-mig` 수동 |

주의:
- `kbl-ops-mig` 에 automated sync·selfHeal 을 켜지 않는다 (예고 없는 재분할 방지)
- ClusterPolicy 는 SSA 로 MIG 필드만 소유한다. **파일에서 필드를 지우지 않는다** (지우면 기본값 `single` 로 돌아감). ClusterPolicy 나머지는 콘솔에서 관리
- 노드 이름이 틀리면 SSA 가 가짜 Node 객체를 만들 수 있다
- `migManager.config.default: all-disabled` 는 라벨 없는 노드의 기본값일 뿐, 분할은 3단계 라벨로 일어난다
- MIG HardwareProfile 에는 GPU 노드 taint 용 `scheduling.tolerations` 가 없다 → 노드 taint 가 있으면 추가

확인:
```bash
oc get node <노드> -L nvidia.com/mig.config,nvidia.com/mig.config.state      # success
oc get node <노드> -o jsonpath='{.status.allocatable}' | tr ',' '\n' | grep nvidia.com
oc logs -n nvidia-gpu-operator -l app=nvidia-mig-manager --tail=50
```

---

## 7. 기타

| 케이스 | 고칠 파일 | 앱 / Sync | 비고 |
|---|---|---|---|
| 가드레일 규칙 변경 | `ops/guardrail-rules/rules/<규칙>/` | `kbl-ops-guardrail-rules` 자동 | `oc kustomize ops/guardrail-rules` 로 확인. ConfigMap 이 바뀌면 NeMo 파드 재기동 |
| 가드레일에 모델 추가 | ① `ops/guardrail-rules/models/<모델>.yaml` + `kustomization.yaml` generator 항목 ② `ops/guardrail/30-nemoguardrails.yaml` `nemoConfigs` 에 `{name: pii-<모델>, configMaps: [nemo-pii-<모델>]}` | ① 자동(wave 2) ② 자동(wave 1) | **① 이 먼저 반영돼야** NeMo 가 뜬다 → 두 커밋으로 나누거나 ① 확인 후 ② |
| 가드레일에서 모델 제거 | ② CR 에서 먼저 제거 → ① generator·모델 파일 삭제 | ① prune 끔 | **[직접]** `oc delete configmap nemo-pii-<모델> -n kbl-guardrail` |
| MLflow 기록 권한 | 에이전트 ns 등록 파일의 `<ns>-mlflow` RoleBinding (`ops/agent/mlflow.md`) | `kbl-ops-agent` 자동 | 워크벤치는 RHOAI 가 자동 바인딩 |
| Argo 앱 추가 | `ops/gitops/apps/<번호>-<이름>.yaml` + (AI팀 조회 대상이면) `appprojects.yaml` `developers` | `kbl-root` 자동 / **[직접]** `oc apply -f ops/gitops/appprojects.yaml` | 번호 = sync-wave 순서 |
| Argo 앱 이름·경로 변경 | Application 파일 수정(경로) / 새 파일(이름) | `kbl-root` 자동 | 이름 변경 시 옛 앱은 남는다 → 새 앱이 Synced 된 뒤 **[직접]** `oc delete application <옛 이름> -n openshift-gitops` (finalizer 없음 → 리소스 유지) |
| 저장소 주소 변경 (고객 사내 Git) | `ops/gitops/root-application.yaml`, `ops/gitops/apps/*.yaml` `repoURL`, `appprojects.yaml` `sourceRepos` | **[직접]** root·AppProject `oc apply` | 폐쇄망 설치 시 1회 |
| 모델 카탈로그 | `uv run scripts/model-catalog.py` → `ops/models/CATALOG.md` | (Git 문서) | Raw 모델 변경과 같은 커밋 |
| HardwareProfile | 4장 | | |
| Perses 대시보드 조회 대상 ns 추가 | `ops/platform/rbac-ai-monitoring.yaml` 에 RoleBinding 추가 | `kbl-ops-platform` **수동** | |
| Grafana 접근 그룹 | `ops/platform/rbac-ai-monitoring.yaml` RoleBinding `kbl-ai-grafana-access` (ns `grafana`) | `kbl-ops-platform` **수동** | 로그인 조건은 Grafana CR 의 oauth-proxy `-openshift-sar` (observability `grafana-install/03-grafana.yaml`, `oc apply`) |
| 알림 규칙 (성능·파드 상태) | `ops/kbl-models/60-prometheusrule-llm-serving.yaml`, `ops/kbl-maas/60-prometheusrule-llm-serving.yaml` (두 파일을 같이) | `kbl-ops-kbl-models`·`kbl-ops-kbl-maas` 자동 | 그룹 `kbl-llm-serving`(vLLM 성능), `kbl-model-pod-health`(Deployment 가용·CrashLoop·OOM·Pending·이미지). OpenShift 기본 Pod 알림은 openshift-* 만 본다. 전달은 Alertmanager 수신처 설정 필요 |

### 7.1 이 리포 밖에서 관리하는 것
| 항목 | 위치 |
|---|---|
| RHOAI Auth CR (`adminGroups`, `allowedGroups`) | openshift-cluster-gitops |
| MaaS 테넌트 설정 (`MaasTenantConfig`, 키 만료 상한) | openshift-cluster-gitops |
| GPU Operator ClusterPolicy (MIG 필드 외) | 콘솔 / openshift-cluster-gitops |
| 에이전트 앱 Deployment, SA `ocp-app-sa` | 에이전트팀 |
| 관측성 스택 (`kbl-observability`, Perses 대시보드) | observability 프로젝트 |
| EvalHub 평가 권한 | eval 리포 |
| Git 저장소 권한 (AI팀 조회만) | Git 서버 |

### 7.2 자주 쓰는 확인
```bash
oc get application -n openshift-gitops                                    # 앱 상태
oc get application <앱> -n openshift-gitops -o jsonpath='{.status.operationState.message}{"\n"}'   # 마지막 sync 결과
oc get application <앱> -n openshift-gitops -o jsonpath='{range .status.resources[?(@.status!="Synced")]}{.kind}/{.name} {.status}{"\n"}{end}'   # 어긋난 리소스
oc get rolebinding -n kbl-models -o wide | grep model-caller              # 모델 호출자 목록
oc get rolebinding -n kbl-guardrail -o wide | grep guardrail-caller       # NeMo 호출자 목록
```
