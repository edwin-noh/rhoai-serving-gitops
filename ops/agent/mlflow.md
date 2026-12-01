# 에이전트 파드에서 MLflow 로 트레이스 남기기

에이전트 네임스페이스(예: `kai-agent`)의 파드가 RHOAI MLflow 에 트레이스·실험을 기록하는 데 필요한 것을 정리한다.
기준: RHOAI 3.5 *Working with MLflow*. MLflow 는 3.4 부터 GA 다 (*Release notes* "MLflow integration").
"테스트 클러스터 확인" 이라고 적은 값은 문서가 아니라 rhoai-35 클러스터에서 본 값이다. 고객 클러스터에서 한 번 더 확인한다.

## 1. 체크리스트

| 누가 | 할 일 | 절 |
|---|---|---|
| Ops | 에이전트 ns 에 MLflow RoleBinding (`ops/agent/<ns>.yaml`) | 2 |
| Ops | MLflow 컴포넌트·MLflow CR 이 있는지, 트레이스 저장소·보존 정책 | 6 |
| 에이전트팀 | 이미지에 `mlflow[kubernetes]>=3.11` | 3 |
| 에이전트팀 | 파드 SA·토큰 마운트·환경 변수 | 4 |
| 에이전트팀 | 코드에서 트레이스 켜기, 민감정보 처리 | 5, 6 |
| Ops | (플러그인을 못 쓰는 클라이언트만) 전용 SA·만료 없는 토큰 Secret | 4.1 |
| 함께 | 확인 절차 | 7 |

## 2. 권한 (Ops)

MLflow 서버는 요청마다 **호출자 토큰으로 SelfSubjectAccessReview** 를 해서 `mlflow.kubeflow.org` 그룹의 pseudo-resource 권한을 확인한다.
pseudo-resource 는 실제 리소스가 아니라 RBAC 판단용 이름이다. 프로젝트(네임스페이스) = MLflow workspace 다 (문서 2.3 "RBAC model for MLflow API usage").

| pseudo-resource | 대상 |
|---|---|
| `experiments` | 실험, run, **trace**, artifact, logged model, scorer |
| `registeredmodels` | 등록 모델, 모델 버전, 프롬프트 |
| `datasets` | 평가 데이터셋 |

SA 에는 사람용 롤(admin/edit/view) 대신 문서가 안내하는 통합 롤 `mlflow-operator-mlflow-integration` 을 준다.
워크벤치가 자동으로 받는 `<노트북>-mlflow` RoleBinding 과 같은 롤이다 (문서 4.7.3).
롤 내용(테스트 클러스터 확인): `experiments`·`registeredmodels`·`datasets` get/list/create/update, `gatewayendpoints`·`mcpservers` get/list, `gatewayendpoints/use` create.

이 리포에서는 `kai-agent.yaml` 의 `(4)` 에 있다. 에이전트 앱 SA `ocp-app-sa`(에이전트팀이 만든다)에만 준다.
워크벤치는 RHOAI 가 노트북마다 `<노트북>-mlflow` 바인딩을 자동으로 주므로 따로 넣지 않는다.

```yaml
apiVersion: rbac.authorization.k8s.io/v1
kind: RoleBinding
metadata:
  name: kai-agent-mlflow
  namespace: kai-agent
roleRef:
  apiGroup: rbac.authorization.k8s.io
  kind: ClusterRole
  name: mlflow-operator-mlflow-integration
subjects:
  - kind: ServiceAccount
    name: ocp-app-sa
    namespace: kai-agent
```

더 좁히려면: Role 에 `resourceNames: [<실험 이름>]` + `experiments` get/list/update 만 준다 (문서 2.3 "Resource-name granularity").
이때는 create 가 없으므로 실험을 미리 만들어 둔다.

## 3. 의존성 (에이전트 이미지)

```bash
pip install "mlflow[kubernetes]>=3.11"
```

### `[kubernetes]` 는 꼭 넣어야 하나

| 인증 방식 | `kubernetes` 패키지 | 이유 |
|---|---|---|
| 플러그인 (`MLFLOW_TRACKING_AUTH=kubernetes-namespaced`, 4절) | **필수** | 플러그인이 시작할 때 `from kubernetes import client, config` 를 시도하고, 없으면 `MlflowException` ("The 'kubernetes' package is required ...")으로 멈춘다 |
| 고정 토큰 (`MLFLOW_TRACKING_TOKEN` + `MLFLOW_WORKSPACE`, 4.1) | 불필요 | 플러그인을 쓰지 않는다 |

- `[kubernetes]` extra 가 추가하는 것은 `kubernetes` 파이썬 클라이언트 **하나뿐**이다 (PyPI mlflow 3.13.0 메타데이터: `kubernetes; extra == "kubernetes"`).
  그래서 `mlflow` 와 `kubernetes` 를 따로 적어도 같다
- 파드 안에서는 플러그인이 토큰·네임스페이스를 SA 파일(`/var/run/secrets/kubernetes.io/serviceaccount/token`, `namespace`)에서 직접 읽는다.
  `kubernetes` 패키지는 SA 파일이 없을 때 kubeconfig 를 읽는 데만 쓰이지만, 위의 설치 검사 때문에 파드에서도 있어야 한다
- 인증 플러그인은 mlflow 본체(`mlflow/tracking/request_auth/kubernetes_request_auth_provider.py`)에 들어 있고 코드에서 등록된다 (entry point 아님).
  **MLflow SDK 3.11 이상이면 따로 받을 패키지가 없다** (문서 3.5 NOTE). `mlflow-skinny` 에도 같은 플러그인이 있다 → 가벼운 이미지는 `mlflow-skinny[kubernetes]`
  (skinny 는 기본 tracking 만 포함, 문서 4.4 NOTE)

근거: 업스트림 MLflow 3.13.0 (mlflow-skinny wheel) 소스 확인. 버전이 바뀌면 다시 확인한다.

### requirements.txt 로 관리

```text
# requirements.in — 사람이 관리 (최상위 패키지만). 버전은 고객 클러스터 서버 버전에 맞춘다 (oc get mlflow -A 의 VERSION)
mlflow[kubernetes]==3.13.0
```

```bash
# 하위 의존성까지 버전·해시 고정 (Nexus 나 인터넷에 닿는 곳에서)
pip install pip-tools
pip-compile --generate-hashes -o requirements.txt requirements.in
```

- `>=3.11` 만 두면 빌드할 때마다 최신이 들어와 이미지가 달라지고, 서버보다 새 SDK 가 들어올 수 있다. SDK·서버 호환 범위는 문서에 "3.11 이상" 외에는 없으므로 서버 버전에 맞춰 고정한다.
  범위로 둘 때는 상한도 둔다: `mlflow[kubernetes]>=3.11,<3.15`
- 폐쇄망: 고정한 버전이 Nexus 에 모두 있어야 한다. 해시를 넣으면 Nexus 에서 받은 파일이 생성 때와 같은지도 검사된다
- Nexus 주소는 requirements 파일이 아니라 빌드 인자로 둔다 (테스트·고객 환경에서 같은 파일 사용)
  ```dockerfile
  COPY requirements.txt /tmp/requirements.txt
  ARG PIP_INDEX_URL=https://<nexus>/repository/<pypi-repo>/simple
  ARG PIP_CERT=/etc/pki/ca-trust/source/anchors/nexus-ca.crt   # 사설 CA 일 때
  RUN pip install --no-cache-dir -r /tmp/requirements.txt
  ```

### 그 밖에
- **이미지 빌드 때 넣는다.** 실행 중인 파드에 `pip install` 하면 재시작할 때 사라진다
- 프레임워크 자동 트레이스(5절)를 쓰면 그 프레임워크(openai, langchain 등)도 이미지에 있어야 한다 (보통 이미 있음)
- 버전: 문서 기준 서버 3.13.0, SDK 3.11 이상 (문서 3.5). 테스트 클러스터의 MLflow 리소스는 3.14.0 으로 표시된다

## 4. 파드 설정

### 서비스 어카운트
- `serviceAccountName: ocp-app-sa` (RoleBinding 이 이 SA 하나만 대상이다. 다른 SA 로 실행하면 403)
- SA 토큰이 마운트되어 있어야 한다. `automountServiceAccountToken: false` 면 플러그인이 인증 정보를 못 찾는다
- 플러그인이 마운트된 토큰 파일을 읽고, **워크스페이스는 SA 의 네임스페이스로 자동** 정한다 (문서 3.2). `mlflow.set_workspace()` 나 `MLFLOW_WORKSPACE` 는 다른 프로젝트에 쓸 때만

### 환경 변수

| 변수 | 값 | 설명 |
|---|---|---|
| `MLFLOW_TRACKING_URI` | `https://mlflow.redhat-ods-applications.svc:8443/mlflow` (권장) | 클러스터 내부 Service. gateway·외부 인증서를 거치지 않는다 (테스트 클러스터 확인: 서버 `--static-prefix=/mlflow`, 8443) |
| | 또는 `https://<gateway 호스트>/mlflow` | 문서 기준 URL (3.2, 4.7.2). 워크벤치에 주입되는 값과 같다. 이 경우 ingress 인증서 CA 를 파드가 신뢰해야 한다 |
| `MLFLOW_TRACKING_AUTH` | `kubernetes-namespaced` | SA 토큰 인증 플러그인 (문서 3.2) |
| `MLFLOW_TRACKING_SERVER_CERT_PATH` | `/var/run/secrets/kubernetes.io/serviceaccount/service-ca.crt` | 내부 URL 일 때. MLflow Service 인증서는 OpenShift service CA 가 서명한다(`mlflow-tls`). 이 CA 파일은 OpenShift 가 모든 파드에 마운트한다 |
| `MLFLOW_EXPERIMENT_NAME` | 예: `kai-agent-traces` | (선택) 코드에서 `set_experiment` 를 안 할 때 |
| `NO_PROXY` | 기존 값 + `.svc,.cluster.local` | 클러스터 전역 프록시가 파드에 주입되는 환경이면 내부 주소가 프록시로 가지 않게 |

쓰지 않는 것: 마운트된 SA 토큰(또는 `oc whoami --show-token` 의 사용자 토큰)을 `MLFLOW_TRACKING_TOKEN` 에 복사해 넣는 방식. 둘 다 만료되는데 환경 변수는 갱신되지 않는다. 플러그인은 kubelet 이 갱신하는 토큰 파일을 다시 읽는다 (60초 캐시, MLflow 3.13.0 소스). `oc whoami --show-token` 예시(문서 3.1)는 사람이 작업 PC 에서 쓰는 방법이다. 플러그인을 쓸 수 없을 때는 4.1 의 만료 없는 SA 토큰을 쓴다.

### Deployment 예시

```yaml
apiVersion: apps/v1
kind: Deployment
metadata:
  name: agent
  namespace: kai-agent
spec:
  replicas: 1
  selector:
    matchLabels: {app: agent}
  template:
    metadata:
      labels: {app: agent}
    spec:
      serviceAccountName: ocp-app-sa
      automountServiceAccountToken: true
      containers:
        - name: agent
          image: <nexus>/agents/kai-agent@sha256:<digest>   # mlflow[kubernetes]>=3.11 포함
          env:
            - name: MLFLOW_TRACKING_URI
              value: https://mlflow.redhat-ods-applications.svc:8443/mlflow
            - name: MLFLOW_TRACKING_AUTH
              value: kubernetes-namespaced
            - name: MLFLOW_TRACKING_SERVER_CERT_PATH
              value: /var/run/secrets/kubernetes.io/serviceaccount/service-ca.crt
            - name: MLFLOW_EXPERIMENT_NAME
              value: kai-agent-traces
```

### 4.1 대안: 만료 없는 SA 토큰 Secret (플러그인을 쓸 수 없을 때만)

대상: 클러스터 밖에서 MLflow 를 부르는 프로그램, SDK 3.11 미만 등 `kubernetes-namespaced` 플러그인을 쓸 수 없는 클라이언트.
파드 안이라면 4절(마운트 토큰 + 플러그인)을 쓴다. 이 리포의 같은 방식 예: `../kbl-models/50-model-callers.yaml` 의 `playground-caller-token`.

**1) 전용 SA + 토큰 Secret + MLflow 권한 (Ops, `ops/agent/<ns>.yaml` 에 추가)**

```yaml
# MLflow 기록 전용 SA. 다른 권한(kbl-models 호출 등)을 주지 않는다
apiVersion: v1
kind: ServiceAccount
metadata:
  name: mlflow-writer
  namespace: kai-agent
automountServiceAccountToken: false
---
# data 는 비워 둔다. 컨트롤러가 token·ca.crt·namespace 를 채운다 (Git 에 토큰 값이 들어가지 않는다)
apiVersion: v1
kind: Secret
metadata:
  name: mlflow-writer-token
  namespace: kai-agent
  annotations:
    kubernetes.io/service-account.name: mlflow-writer
type: kubernetes.io/service-account-token
```

- 권한: 2절의 `kai-agent-mlflow` 는 `ocp-app-sa` 만 대상이라 이 SA 는 받지 못한다. 쓰려면 `kai-agent-mlflow` 의 subjects 에 `mlflow-writer` 를 추가한다.
  kbl-models 호출 권한(`caller-kai-agent`)은 주지 않는다 (고정 토큰이 유출돼도 범위가 MLflow 로 제한된다)
- 토큰 확인: `oc get secret mlflow-writer-token -n kai-agent -o jsonpath='{.data.token}' | base64 -d`

**2) 클라이언트 환경 변수** (문서 3.1 의 수동 방식: 토큰 + workspace)

```yaml
env:
  - name: MLFLOW_TRACKING_URI
    value: https://mlflow.redhat-ods-applications.svc:8443/mlflow   # 클러스터 밖이면 https://<gateway 호스트>/mlflow
  - name: MLFLOW_TRACKING_TOKEN
    valueFrom:
      secretKeyRef: {name: mlflow-writer-token, key: token}
  - name: MLFLOW_WORKSPACE
    value: kai-agent            # 플러그인을 안 쓰므로 workspace 를 직접 지정
  - name: MLFLOW_TRACKING_SERVER_CERT_PATH
    value: /var/run/secrets/kubernetes.io/serviceaccount/service-ca.crt   # 내부 URL 일 때
```

- `MLFLOW_TRACKING_AUTH=kubernetes-namespaced` 는 넣지 않는다 (플러그인이 다른 곳에서 토큰을 찾으려 할 수 있다)
- 클러스터 밖 클라이언트는 Secret 대신 토큰 값을 그쪽 비밀 저장소에 둔다. 인증서는 ingress CA 를 쓴다

**3) 회수·교체**
- Secret 을 지우면 그 토큰은 즉시 무효. 다시 만들면 새 토큰이 발급된다
- 환경 변수는 파드 기동 때 읽으므로 교체 후 파드를 재시작한다

**주의**

| 항목 | 내용 |
|---|---|
| 보안 | 만료가 없다. 유출되면 Secret 을 지울 때까지 그 SA 권한으로 쓸 수 있다 → 전용 SA, 최소 권한, 정기 교체 |
| 감사 | 여러 클라이언트가 같은 토큰을 쓰면 누가 기록했는지 구분이 안 된다 → 클라이언트마다 SA·토큰을 따로 |
| 정리 정책 | 쿠버네티스 1.30+ 의 `LegacyServiceAccountTokenCleanUp` 은 오래 안 쓴 legacy 토큰을 정리한다. 주 대상은 자동 생성 토큰이지만 수동 Secret 도 해당되는지는 OpenShift 4.22 에서 확인하지 않았다 (Secret 의 `kubernetes.io/legacy-token-last-used` 라벨 확인) |
| GitOps | Secret 은 annotation 만 Git 에 두고 `data` 는 컨트롤러가 채운다. Argo CD 는 Git 에 없는 필드라 되돌리지 않는다 (playground-caller-token 과 같음) |

## 5. 코드 (업스트림 MLflow API)

```python
import mlflow

mlflow.set_experiment("kai-agent-traces")   # 없으면 만든다 (create 권한 필요)

# 방법 1: 프레임워크 자동 트레이스 (쓰는 프레임워크 하나만)
mlflow.openai.autolog()        # OpenAI 호환 클라이언트 (vLLM·MaaS 호출 포함)
# mlflow.langchain.autolog()

# 방법 2: 직접 span 지정
@mlflow.trace
def answer(question: str) -> str:
    ...
```

## 6. 그 밖에 빠지기 쉬운 것

| 항목 | 내용 |
|---|---|
| MLflow 가 켜져 있는지 | DSC 에서 MLflow Operator 컴포넌트가 Managed 이고 MLflow CR 이 있어야 한다 (문서 4.2). 확인: `oc get mlflow -A` |
| 네트워크 | MLflow NetworkPolicy(`mlflow`)는 모든 네임스페이스에서 8443 을 받는다 (테스트 클러스터 확인). 에이전트 ns 에 egress default-deny 를 두면 `redhat-ods-applications` 8443 egress 를 연다 (`../../examples/agent-client.yaml` 의 NetworkPolicy 에 추가) |
| 트레이스 저장소 | 테스트 클러스터 서버는 artifact 를 `file:///mlflow/artifacts` 에 둔다. 문서상 파일 시스템은 개발·테스트용, 운영은 S3 호환 스토리지 (문서 3.6) |
| 보존·아카이브 | 트레이스가 쌓이면 DB·스토리지가 커진다. MLflow CR `spec.traceArchival` 로 오래된 span payload 를 아카이브한다 (문서 6장). 보존 기간을 정한다 |
| 민감정보 | 트레이스에는 프롬프트·응답 원문이 들어간다. 고객 개인정보가 포함될 수 있으므로 기록 전 마스킹하거나 기록 대상을 정한다. MLflow 접근 권한도 이 기준으로 준다 |
| workspace 격리 | 트레이스는 에이전트 ns 의 workspace 에만 보인다. 다른 프로젝트 사람이 보려면 그 ns 에 MLflow view 권한(사람용 `view` 롤에 포함)이 필요하다 |
| SA 범위 | RoleBinding 이 `ocp-app-sa` 하나만 대상이다. 다른 job 이 기록해야 하면 그 SA 를 subjects 에 추가한다 (워크벤치는 자동 바인딩) |

## 7. 확인 절차

1. 의존성 (에이전트 파드, 앱 컨테이너·앱이 쓰는 python 으로)
   ```bash
   oc exec -n kai-agent <파드> -c <컨테이너> -- python3 -c '
   import mlflow; print("mlflow", mlflow.__version__)              # 3.11 이상
   import kubernetes; print("kubernetes", kubernetes.__version__)  # [kubernetes] extra
   from mlflow.tracking.request_auth.kubernetes_request_auth_provider import KubernetesNamespacedRequestAuthProvider
   print("auth plugin OK")'
   # 어느 줄에서 ModuleNotFoundError/ImportError 가 나는지로 빠진 것을 안다
   oc exec -n kai-agent <파드> -c <컨테이너> -- env | grep -E "MLFLOW|NO_PROXY"
   ```
2. 권한 (관리자 터미널). pseudo-resource 라 `oc auth can-i` 로는 확인이 안 된다 → SubjectAccessReview (조회만, 저장 안 됨)
   ```bash
   oc create -o jsonpath='{.status.allowed}{"  "}{.status.reason}{"\n"}' -f - <<'EOF'
   apiVersion: authorization.k8s.io/v1
   kind: SubjectAccessReview
   spec:
     user: system:serviceaccount:kai-agent:ocp-app-sa
     groups: [system:serviceaccounts, system:serviceaccounts:kai-agent, system:authenticated]
     resourceAttributes: {namespace: kai-agent, group: mlflow.kubeflow.org, resource: experiments, verb: create}
   EOF
   ```
   `true  RBAC: allowed by RoleBinding "kai-agent-mlflow/kai-agent"` 이어야 한다. 다른 SA(예: `default`)로 바꾸면 `false` 가 나와야 한다
3. 실제 기록 (파드에서. `rbac-check` 실험과 run 이 하나 생긴다)
   ```bash
   oc exec -n kai-agent <파드> -c <컨테이너> -- python3 -c '
   import mlflow
   mlflow.set_experiment("rbac-check")
   with mlflow.start_run(): mlflow.log_param("ok", 1)
   print("OK")'
   ```
4. RHOAI 대시보드 MLflow 화면에서 프로젝트(workspace) `kai-agent` 의 실험·트레이스 확인

## 8. 문제 해결

| 증상 | 원인 | 조치 |
|---|---|---|
| `ModuleNotFoundError: No module named 'mlflow'` | 이미지에 없음, 또는 다른 컨테이너·다른 python 으로 실행 | `-c <컨테이너>`, 앱 프로세스의 python(`cat /proc/1/cmdline`) 확인 → 없으면 이미지에 추가(3절) |
| 403 | RoleBinding 없음·다른 ns 의 workspace 지정 | 2절 SAR 로 확인. `MLFLOW_WORKSPACE`/`set_workspace` 를 다른 ns 로 두지 않았는지 |
| SSL 인증서 오류 | 파드가 서버 인증서를 신뢰하지 않음 | 내부 URL + `MLFLOW_TRACKING_SERVER_CERT_PATH`(service CA), gateway URL 이면 ingress CA 마운트 |
| `JSON decode error` / HTML 응답 | 토큰이 없거나 잘못됨 → 로그인 페이지가 돌아옴 (문서 3.4) | `MLFLOW_TRACKING_AUTH=kubernetes-namespaced`, SA 토큰 마운트 확인 |
| `The 'kubernetes' package is required to use the Kubernetes auth providers` | `kubernetes` 패키지 없음 (`[kubernetes]` 없이 설치) | `mlflow[kubernetes]` 로 재설치 (3절) |
| 인증 플러그인을 못 찾음 (`kubernetes_request_auth_provider` import 실패) | SDK 3.11 미만 | `mlflow[kubernetes]>=3.11` |
| 연결 타임아웃 | egress NetworkPolicy, 프록시 | 6절 네트워크, `NO_PROXY` |
| 404 | URI 경로 | 내부 URL 은 `/mlflow` 까지 포함 |
| 고정 토큰 쓰는 클라이언트가 갑자기 401/403 | Secret 삭제·재생성으로 토큰이 바뀜, 또는 legacy 토큰 정리 | 4.1 의 Secret 토큰 다시 확인, 파드 재시작 |

근거: RHOAI 3.5 *Working with MLflow* 2.3, 3.2, 3.4, 3.5, 3.6, 4.2, 4.4, 4.7, 6장 / *Release notes* "MLflow integration" / 업스트림 MLflow 3.13.0 소스 (`kubernetes_request_auth_provider.py`, PyPI 메타데이터)
