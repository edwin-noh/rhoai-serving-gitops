# 모델 호출자(에이전트 네임스페이스) 등록

`kbl-models` 의 InferenceService 는 토큰 인증이 필수다. 호출하려면 **네트워크**와 **토큰 권한**이 모두 필요하고,
이 폴더의 파일 하나(`<에이전트 ns>.yaml`)가 둘을 함께 연다. Argo CD 앱: `../gitops/apps/12-kbl-ops-agent.yaml`.

| 항목 | 리소스 | 효과 |
|---|---|---|
| 네트워크 | Namespace 라벨 `kblife.co.kr/model-consumer: "true"` | `kbl-models` 의 8443(kube-rbac-proxy)로 접속 가능 (`../kbl-models/36-netpol-ingress.yaml`) |
| 신원 | 에이전트 공통 ServiceAccount **`ocp-app-sa`** (에이전트 ns, **에이전트팀이 생성**) | 에이전트 파드가 이 SA 로 실행. 이 리포는 SA 를 만들지 않고 바인딩·토큰 Secret 만 둔다 |
| 토큰 | Secret `ocp-app-sa-token` (`kubernetes.io/service-account-token`, 장기 토큰) | 에이전트 컨테이너에 env `TOKEN` 으로 넣어 Bearer 로 전송. 만료되지 않는다 (아래 "토큰 교체·회수") |
| 권한 | RoleBinding (ns `kbl-models`) → Role `model-caller`, subject = 그 SA 하나 | `kbl-models` 의 **모든** ISVC 호출 가능 (`../kbl-models/50-model-callers.yaml`). 다른 SA(워크벤치 등)는 호출 불가 |
| 가드레일 | RoleBinding `guardrail-caller-<ns>` (ns `kbl-guardrail`) → ClusterRole `view`, subject = 그 SA | NeMo Guardrails(`enable-auth`) 호출 가능 ([../guardrail/README.md](../guardrail/README.md)) |

모델을 추가할 때는 할 일이 없다. 호출자를 추가할 때만 파일을 하나 추가한다.
MaaS(llm-d) 모델은 Kubernetes RBAC 를 쓰지 않는다 — `../maas-policy/` 의 Subscription/AuthPolicy 에 사용자 그룹을 넣는다.
MLflow 트레이스·실험 기록(권한·의존성·환경 변수·확인 절차)은 [mlflow.md](mlflow.md) 에 따로 정리했다.
장기 토큰을 쓰는 이유와 보안상 주의는 [../../에이전트_모델호출_인증.md](../../에이전트_모델호출_인증.md) 에 있다.

## 등록
1. 에이전트팀이 에이전트 네임스페이스에 SA `ocp-app-sa` 를 **먼저** 만든다
   (SA 가 없으면 토큰 컨트롤러가 토큰 Secret 을 지우고 Argo 가 다시 만드는 반복이 생긴다)
2. `kai-agent.yaml` 을 복사해 `<에이전트 ns>.yaml` 로 저장하고 네임스페이스를 바꾼다 (SA 이름은 `ocp-app-sa` 그대로)
3. 커밋 → `kbl-ops-agent` 앱이 동기화
4. 확인
   ```bash
   oc get ns <에이전트 ns> -L kblife.co.kr/model-consumer
   oc auth can-i get inferenceservices/<모델> -n kbl-models --as=system:serviceaccount:<에이전트 ns>:ocp-app-sa # yes
   oc auth can-i get inferenceservices/<모델> -n kbl-models --as=system:serviceaccount:<에이전트 ns>:default    # no
   oc get secret ocp-app-sa-token -n <에이전트 ns> -o jsonpath='{.data.token}' | wc -c   # 0 보다 크면 토큰 발급됨 (값은 출력하지 않는다)
   ```
5. 에이전트팀에 클라이언트 예시 전달: `../../examples/agent-client.yaml`

## 워크벤치 프로젝트로 쓰기 (AI 개발자)

AI 개발자·AI admin 은 프로젝트를 만들 수 없고(`../platform/rbac-self-provisioner.yaml`), 쓰기 권한은 여기 등록된 네임스페이스의 워크벤치뿐이다.
조회는 이 네임스페이스와 kbl-models·kbl-maas 의 `view` 뿐이다.
`kai-agent.yaml` 처럼 아래를 넣으면 RHOAI 대시보드에서 그 프로젝트의 워크벤치를 쓸 수 있다.

| 항목 | 리소스 | 효과 |
|---|---|---|
| 대시보드 표시 | Namespace 라벨 `opendatahub.io/dashboard: "true"` | 대시보드 Projects 목록에 나온다 |
| 권한 | RoleBinding `kbl-ai-workbench` → ClusterRole `kbl-ai-workbench` | 워크벤치(Notebook)·스토리지(PVC)·연결(Secret/ConfigMap) 관리, 파드·로그 조회. Deployment/Pod 직접 생성 불가 |
| 조회 | RoleBinding `kbl-ai-developers-view` → ClusterRole `view` | 대시보드가 프로젝트 화면을 그릴 때 읽는 리소스 (없으면 Create workbench 가 막힌다) |
| 모델 호출 | — | 워크벤치 SA 는 Raw 모델 호출 권한이 없다. 워크벤치에서는 MaaS 모델을 개인 API 키로 부른다 |

근거: RHOAI 3.5 *Working on projects* 5장 "Manage access to projects" (워크벤치 커스텀 롤).
대시보드가 쓰는 verb 는 문서에 목록이 없어 대시보드로 직접 만들어 보며 확인한다. 권한 오류가 나면 해당 리소스·verb 를 롤에 추가한다.

## 토큰 교체·회수
- 교체: `oc delete secret ocp-app-sa-token -n <에이전트 ns>` → Argo 가 다시 만들고 새 토큰이 채워진다. 에이전트 파드를 재시작해야 env `TOKEN` 이 바뀐다
- 회수: `caller-<ns>`(kbl-models), `guardrail-caller-<ns>`(kbl-guardrail) RoleBinding 에서 `ocp-app-sa` 를 빼면 즉시 403
- 주의: 에이전트 ns 의 `kbl-ai-workbench` 롤(AI 개발자·AI admin)은 Secret 을 읽을 수 있어 이 토큰도 읽힌다

## 해지
- 파일을 지우고 커밋한다. 앱이 `prune: false` 라 리소스는 남으므로 **직접 지운다**:
  ```bash
  oc delete rolebinding caller-<에이전트 ns> -n kbl-models
  oc delete rolebinding guardrail-caller-<에이전트 ns> -n kbl-guardrail
  oc label namespace <에이전트 ns> kblife.co.kr/model-consumer-
  ```
  (Namespace 는 `Delete=false` 라 Argo 가 지우지 않는다. SA 는 에이전트팀과 협의해 삭제)
- 이미 발급된 SA 토큰은 RoleBinding 을 지우는 즉시 403 이 된다 (프록시가 매 요청 SubjectAccessReview)
