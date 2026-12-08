# MaaS 외부 접근 차단

MaaS 모델을 **클러스터 밖에서는 호출하지 못하게** 하고, 클러스터 안 에이전트·RHOAI 대시보드의 MaaS 기능(키 발급, 모델 호출, 토큰 한도)은 그대로 쓰는 방법이다.
테스트 클러스터(OpenShift 4.22, RHOAI 3.5.4)에서 2026-12-03 에 시험했다. 이 동작은 OpenShift router·Gateway 기준이며 RHOAI 3.5 문서에는 없다(**3.5 미확인**).

---

## 1. 결론
- **Route `maas-gateway-route` 를 지우면 안 된다.** 대시보드의 API 키 관리가 외부 호스트명(`maas.apps.<도메인>`)으로 maas-api 를 부른다 (3절).
- **Route 에 출발지 IP 제한을 건다**: annotation `haproxy.router.openshift.io/ip_whitelist` 에 클러스터 파드 대역(+ 허용할 사내 대역)만 둔다.
  router 는 클러스터 안 파드 요청의 출발지를 **파드 IP** 로 보므로, 파드 대역만 허용해도 내부 호출·대시보드는 통과하고 외부는 연결이 끊긴다 (4절 시험 결과).

## 2. MaaS 외부 노출 구조
```
외부 PC ─┐
         ├─ DNS maas.apps.<도메인> → ingress VIP → router ─ Route maas-gateway-route (openshift-ingress, passthrough)
클러스터 ─┘                                                        │   ← ip_whitelist 를 여기에 건다
 안 파드                                                            ▼
                                   Gateway maas-default-gateway (Envoy: Kuadrant 인증·토큰 한도, payload processing, EPP)
                                                                    ▼
                                   HTTPRoute <모델>-kserve-route (kbl-maas, LLMInferenceService 가 만듦) → 모델 파드
```
| 리소스 | 관리 |
|---|---|
| Route `maas-gateway-route` | **openshift-cluster-gitops** (Argo 앱 `openshift-ai-operator`) — 이 리포 아님 |
| Gateway `maas-default-gateway`, AuthPolicy `maas-gateway-auth` | RHOAI / MaaS controller |
| HTTPRoute | LLMInferenceService (`ops/models/maas/`) |
| MaaSModelRef / AuthPolicy·Subscription | 이 리포 `ops/kbl-maas/maas/`, `ops/maas-policy/` |

- 클러스터 안에서도 `maas.apps.<도메인>` 은 DNS 상 ingress VIP(router)를 가리킨다. 그래서 내부 호출도 기본적으로 router 를 거친다.

## 3. 다른 방법을 쓰지 않는 이유
| 방법 | 결과 |
|---|---|
| MaaSAuthPolicy·Subscription 삭제 | 접근 권한만 없어진다(401/403). **주소는 남는다** |
| MaaSModelRef 삭제 | MaaS 게시 해제. 경로 기반 HTTPRoute 는 남는다. 그 모델은 MaaS 로 못 쓴다 |
| LLMISVC `spec.router.gateway` 제거 | 그 모델의 MaaS 경로가 없어진다. 키·한도 없이 workload Service 로만 남는다 |
| **Route `maas-gateway-route` 삭제** | 외부 주소는 없어지지만 **대시보드 API 키 관리가 깨진다** (아래) |
| 내부 전용 IngressController(router 분리) | 호스트명·DNS 분리가 필요하고, gateway listener 호스트명과 maas-ui 가 쓰는 `maas.apps…` 는 operator 가 정한 값이라 맞추기 어렵다 |

**대시보드가 외부 호스트명에 의존하는 근거** (테스트 클러스터 로그):
| 구성 요소 | MaaS 호출 경로 |
|---|---|
| `rhods-dashboard` → `maas-ui` | 내부 Service `odh-dashboard-maas-ui.redhat-ods-applications.svc:8243` |
| `maas-ui` → maas-api (테넌트 조회) | 내부 Service `maas-api.redhat-ai-gateway-infra.svc:8443` |
| `maas-ui` → maas-api (**API 키 검색·설정, 구독 목록**) | **`https://maas.apps.<도메인>/maas-api/...`** (router·Route 경유) |

같은 날 gateway 가 503 일 때 `maas-ui` 로그에 `…/maas-api/v1/api-keys/search`, `…/api-keys/config`, `…/subscriptions` 호출이 503·EOF 로 실패한 것이 함께 찍혔다.
`maas-ui` 가 maas-api 를 내부 주소로 부르게 바꾸는 설정이 있는지는 확인하지 못했다 (Red Hat 문의 대상).

## 4. 시험 결과 (테스트 클러스터, 2026-12-03)
- clusterNetwork `10.128.0.0/14`, machineNetwork `192.168.31.0/24`. 외부 기준 PC `192.168.16.218` (두 대역 밖)
- `maas-gateway-route` 에 `haproxy.router.openshift.io/ip_whitelist="10.128.0.0/14"` 를 임시로 적용 → 시험 후 제거

| 호출 | 적용 전 | 적용 후 |
|---|---|---|
| 외부 PC → `https://maas.apps…/v1/models` | 401 | **000 (연결 거부)** |
| 외부 PC, API 키 포함 | — | **000** |
| 클러스터 파드 → 같은 주소 (DNS, router 경유) | 401 | **401** |
| 클러스터 파드, API 키 포함 | — | **200** |
| 대시보드 `maas-ui` 파드 → `maas.apps…/maas-api/v1/api-keys/config` | 401 | **401** (도달) |
| 적용 중 `maas-ui` 오류 로그 | — | **0건** |
| Argo 앱 `openshift-ai-operator` | Synced | **Synced/Healthy** (Git 에 없는 annotation 은 되돌리지 않음) |

- **router 는 클러스터 안 파드 요청의 출발지를 파드 IP 로 본다** → 노드 대역(machine network)은 넣지 않아도 된다.
- 응답 코드 401 은 "API 키가 필요하다"는 정상 응답이다(도달 성공). 000 은 router 가 연결을 끊었다는 뜻이다.

## 5. 적용 절차 (고객 환경)

### 5.1 사전 확인
```bash
oc get network.config cluster -o jsonpath='{.spec.clusterNetwork[*].cidr}{"\n"}'        # 파드 대역 → 허용 목록에 넣는다
oc get route maas-gateway-route -n openshift-ingress -o jsonpath='{.spec.tls.termination}{"\n"}'   # passthrough
```
- **앞단 LB 의 SNAT 여부**: router 앞에 출발지를 바꾸는 LB 가 있으면 router 에는 LB IP 만 보여 **이 방법이 동작하지 않는다**(외부 요청이 LB IP 로 보여 허용/차단이 틀어짐).
  IngressController 의 PROXY protocol 사용 여부 등 원래 출발지 IP 가 router 까지 전달되는지 네트워크팀과 확인한다.
- **클러스터 밖 사용자 파악**: 사용자 PC 의 코딩 보조 도구, 외부 에이전트 서버 등 클러스터 밖에서 MaaS 를 부르는 곳이 있으면 그 대역을 허용 목록에 추가한다. 없으면 파드 대역만.

### 5.2 반영 (openshift-cluster-gitops)
`maas-gateway-route` 매니페스트에 annotation 을 추가하고 커밋한다 (Argo 앱 `openshift-ai-operator`).
```yaml
metadata:
  annotations:
    # 공백으로 구분한 IP·CIDR 만 접속 허용. 클러스터 파드 대역 + (필요 시) 사내 허용 대역
    haproxy.router.openshift.io/ip_whitelist: "10.128.0.0/14"
```
- 긴급 적용 (Git 반영 전 임시, 클러스터 변경):
  `oc annotate route maas-gateway-route -n openshift-ingress haproxy.router.openshift.io/ip_whitelist="<CIDR ...>" --overwrite`
- 이 리포의 Raw 모델 외부 Route(`ops/kbl-models/routes/*.yaml`)도 같은 annotation 으로 제한할 수 있다 (파일에 주석 예시 있음)

### 5.3 확인
```bash
H=maas.apps.<도메인>
# 1) 클러스터 밖 PC → 000 (연결 거부)
curl -sk -m 8 -o /dev/null -w '%{http_code}\n' https://$H/v1/models
# 2) 클러스터 안 파드 → 401 (키 없음) / 200 (키 포함)
oc exec -n <ns> <파드> -- curl -sk -m 8 -o /dev/null -w '%{http_code}\n' https://$H/v1/models
# 3) 대시보드 경로: maas-ui → maas-api
oc exec -n redhat-ods-applications deploy/maas-ui -- curl -sk -m 8 -o /dev/null -w '%{http_code}\n' https://$H/maas-api/v1/api-keys/config   # 401
oc logs -n redhat-ods-applications deploy/maas-ui --since=10m | grep -c 'level=ERROR'                                                    # 0
# 4) 화면: Gen AI studio → API keys 목록·생성이 정상
```

### 5.4 되돌리기
openshift-cluster-gitops 에서 annotation 을 지우고 커밋한다. 임시 적용이었다면:
`oc annotate route maas-gateway-route -n openshift-ingress haproxy.router.openshift.io/ip_whitelist-`

## 6. 참고: 클러스터 안에서 gateway Service 로 직접 부르기
router 를 거치지 않고 gateway Service 로 바로 연결할 수도 있다 (Route 제한과 무관하게 동작).
- **Host·SNI 는 `maas.apps.<도메인>` 을 유지해야 한다.** gateway listener·인증서가 그 호스트명용이다. Service 이름을 Host 로 쓰면 TLS 단계에서 실패한다(`filter_chain_not_found`).
```bash
H=maas.apps.<도메인>; GW=maas-default-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local
curl -sk --connect-to $H:443:$GW:443 https://$H/v1/models -H "Authorization: Bearer $MAAS_KEY"      # 200
```
- 시험 결과: `/v1/models` 200, 채팅(비스트리밍) 200, 토큰 한도 초과 429, 잘못된 키 403 — 인증·한도·라우팅 모두 동작
- 호출하는 파드의 네임스페이스에 egress NetworkPolicy 가 있으면 `openshift-ingress` 로 나가는 443 을 연다. `kbl-maas` 처럼 egress 가 막힌 네임스페이스에서는 연결되지 않는다.
- 에이전트 설정(hostAliases)·워크벤치 Python 시험: [maas 내부 직접호출.md](maas%20내부%20직접호출.md)

## 7. 함께 확인한 장애: MaaS gateway 503 (`wasm_fail_stream`)
같은 날 테스트 클러스터 MaaS 가 외부·내부 모두 503 이었다.
| 항목 | 내용 |
|---|---|
| 증상 | 모든 요청 503. gateway access log 의 응답 플래그 `wasm_fail_stream` |
| 원인 | SNO 노드 재시작 때 gateway 파드가 kuadrant-operator 보다 먼저 떠서 Kuadrant wasm 모듈(`http://kuadrant-operator-wasm.kuadrant-system.svc:8082/plugin.wasm`) 받기에 실패. Envoy 가 다시 시도하지 않아 인증·한도 필터가 로드되지 않은 채로 남음 |
| 확인 | `oc exec -n openshift-ingress <gateway 파드> -c istio-proxy -- pilot-agent request GET stats \| grep wasm.remote_load` → `fetch_failures` 가 0 보다 큼 |
| 조치 | `oc delete pod -n openshift-ingress -l gateway.networking.k8s.io/gateway-name=maas-default-gateway` → 재생성 후 `fetch_successes: 1`, 키 없이 401 |
| 영향 | 대시보드 `maas-ui` 의 키 조회·발급도 같은 시각 503 |

노드 재시작 후 MaaS 가 503 이면 먼저 이 항목을 본다.
