# MaaS 내부 직접 호출 (gateway Service)

클러스터 안 에이전트·워크벤치가 MaaS 모델을 **Route·router·LB 를 거치지 않고 gateway Service 로 바로** 부르는 방법이다.
API 키 인증·토큰 한도·모델 라우팅은 모두 gateway 에서 처리되므로 Route 경유와 똑같이 적용된다.
이 동작은 OpenShift Gateway API·Envoy 기준이며 RHOAI 3.5 문서에는 없다(**3.5 미확인**). 외부 차단 전반은 [maas 외부접근 차단.md](maas%20외부접근%20차단.md).

---

## 1. 왜 필요한가
- 고객사는 `*.apps` DNS 가 **외부 LB VIP** 를 가리키고 router 가 infra 노드에 있다. 클러스터 파드가 `maas.apps…` 를 부르면 클러스터 밖 LB 를 돌아 들어온다.
- 그래서 router 는 파드 IP 를 보지 못해 Route `ip_whitelist` 로 내부·외부를 구분할 수 없다 (파드 대역만 허용 → 클러스터 파드도 000).
- 에이전트가 gateway Service 로 직접 붙으면 router·LB 와 무관해진다. 외부 차단은 Route 쪽(경로 제한·gateway 정책)이나 LB ACL 로 따로 한다.

## 2. 경로
```
기본      에이전트 ─ DNS maas.apps → LB VIP → router(Route maas-gateway-route) ─┐
직접      에이전트 ─ maas.apps → gateway Service ClusterIP (hostAliases) ───────┴→ Gateway maas-default-gateway (인증·한도) → HTTPRoute → vLLM
```
| 경로 | 인증·한도 | 사용 |
|---|---|---|
| `maas.apps…` → router → gateway | 적용 | 기본. 대시보드 `maas-ui` 는 이 경로만 쓴다 (Route 를 지우면 안 되는 이유) |
| **gateway Service 직접** (Host·SNI = `maas.apps…`) | **적용** | 클러스터 안 에이전트·워크벤치 |
| vLLM workload Service 직접 (`kbl-maas`) | **없음** | 금지. `kbl-maas` ingress NetworkPolicy 가 막는다 |

## 3. 조건: Host·SNI 는 `maas.apps.<도메인>` 그대로
- gateway listener 는 `hostname: maas.apps.<도메인>` 하나이고 인증서도 그 이름용(`router-certs-default`)이다.
- Service 이름(`…openshift-ingress.svc`)을 Host 로 부르면 TLS 단계에서 실패한다 (`filter_chain_not_found`).
- 그래서 **주소는 `https://maas.apps.<도메인>` 그대로 두고, 연결(IP)만 gateway Service 로** 보낸다.

| 방법 | 쓰는 곳 |
|---|---|
| 파드 `hostAliases` (`maas.apps…` → gateway ClusterIP) | 에이전트 Deployment. **코드 변경 없음** |
| curl `--connect-to $H:443:$GW:443` | 점검 |
| Python 에서 DNS 만 바꾸기 (`socket.getaddrinfo` 감싸기) | 워크벤치 시험 스크립트 (5절) |

## 4. 에이전트 Deployment 설정
```bash
# gateway Service 와 ClusterIP
oc get svc -n openshift-ingress -l gateway.networking.k8s.io/gateway-name=maas-default-gateway \
  -o custom-columns=NAME:.metadata.name,CLUSTER-IP:.spec.clusterIP
```
```yaml
spec:
  template:
    spec:
      hostAliases:
        - ip: "<gateway ClusterIP>"            # 예: 172.30.107.8 (테스트 클러스터)
          hostnames: ["maas.apps.<도메인>"]
```
- 코드는 [에이전트_모델호출_인증.md](에이전트_모델호출_인증.md) 10.7 그대로 (`MAAS_URL = https://maas.apps…/v1/chat/completions`, API 키는 Secret 파일).
- **ClusterIP 는 Service 를 다시 만들면 바뀐다** (Gateway 삭제·재생성, RHOAI 재설치). 바뀌면 hostAliases 도 고친다. 점검 항목에 넣는다.
- 인증서 검증: 인그레스 CA 를 파드에 넣고 `verify=<CA 파일>` 로 검증한다 (`openshift-config-managed` 의 ConfigMap `default-ingress-cert`, 사내 CA 면 그 파일).
- egress NetworkPolicy 가 있는 네임스페이스는 gateway 파드로 가는 443 을 연다:
  ```yaml
  - to:
      - namespaceSelector:
          matchLabels:
            kubernetes.io/metadata.name: openshift-ingress
        podSelector:
          matchLabels:
            gateway.networking.k8s.io/gateway-name: maas-default-gateway
    ports:
      - {protocol: TCP, port: 443}
  ```
  (`kbl-maas` 처럼 egress 가 막힌 네임스페이스에서는 이것 없이 연결되지 않는다. `kai-workbench`·`kai-agent` 는 현재 egress 제한 없음)

## 5. 워크벤치에서 시험 (Python)
스크립트: [examples/maas_gateway_direct_test.py](examples/maas_gateway_direct_test.py) — 라이브러리는 `requests` 하나 (워크벤치 기본 이미지에 있음).
- `maas.apps…` 의 DNS 만 gateway Service 로 바꾸고(hostAliases 와 같은 효과) 아래를 차례로 확인한다

| # | 시험 | 기대 |
|---|---|---|
| 1 | 키 없이 `/v1/models` | 401 (gateway 인증 동작) |
| 2 | 틀린 키 | 401 또는 403 |
| 3 | 내 키로 `/v1/models` | 200, 모델 id 목록 |
| 4 | 채팅 비스트리밍 | 200, 답변·usage (빈 본문이면 XX — 고객사 비스트리밍 빈 응답 이슈 확인용) |
| 5 | 채팅 스트리밍 | 200, 청크 수·답변 |

```bash
# 워크벤치 터미널 (파일을 업로드하거나 Git 에서 받아서)
python maas_gateway_direct_test.py                      # 키 입력 (화면에 표시·저장 안 함)
MAAS_DIRECT=0 python maas_gateway_direct_test.py        # 비교: DNS 그대로(router 경유)

# 고객사: 호스트명·Service·CA 지정
MAAS_HOST=maas.apps.<도메인> \
MAAS_GW_SVC=maas-default-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local \
MAAS_CA=/path/to/ingress-ca.crt python maas_gateway_direct_test.py
```
- 끝에 `모두 OK` 가 나오면 직접 경로로 인증·한도·라우팅이 정상이다
- 노트북 셀에서 실행해도 된다 (`getpass` 입력창이 뜬다)
- 키를 셀 출력·노트북 파일·워크벤치 Secret 에 남기지 않는다 (같은 네임스페이스 개발자가 읽을 수 있음)

| 결과 | 원인 |
|---|---|
| 연결 시간 초과 | egress NetworkPolicy (4절) 또는 Service 이름 오류 |
| `SSLError` / handshake 실패 | Host 가 `maas.apps…` 가 아님(`MAAS_HOST` 확인), `MAAS_CA` 가 인그레스 CA 가 아님 |
| 1번이 503 | gateway 의 Kuadrant wasm 로드 실패 → [maas 외부접근 차단.md](maas%20외부접근%20차단.md) 7절 |
| 3번이 403 | 키의 그룹에 MaaSAuthPolicy·Subscription 없음 (`ops/maas-policy/`) |

## 6. 테스트 클러스터 확인 결과 (2026-12-03, curl)
`curl -sk --connect-to $H:443:$GW:443 https://$H/...` 로 확인: `/v1/models` 200, 채팅(비스트리밍) 200, 토큰 한도 초과 429, 틀린 키 403.
Python 스크립트는 같은 경로를 쓴다 (워크벤치 실행 결과는 시험 후 여기에 적는다).

## 7. 외부 차단과의 관계
직접 경로는 Route 제한과 무관하게 동작한다. 그래서 고객사에서는 이렇게 나눈다:
- **에이전트**: gateway Service 직접 (이 문서)
- **대시보드 `maas-ui`**: Route 필요 (`/maas-api/*`)
- **외부 차단**: LB 에서 `maas.apps` 전용 VIP + 노드 대역 ACL, 또는 Route 를 `/maas-api` 로만 제한, 또는 gateway `AuthorizationPolicy` ([maas 외부접근 차단.md](maas%20외부접근%20차단.md))
