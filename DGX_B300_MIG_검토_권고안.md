# DGX B300 MIG 구성 검토 — Qwen27B 호출 구조와 KV 캐시

> **대상 자료**: 고객 원본 표 `references/MIG/kbl-mig.jpeg`, 고객 설명 `references/MIG/kbl-mig-분할근거.md`
> **전제**: 운영 환경은 DGX B300 **1대(GPU 8장)**. Qwen27B 는 `RedHatAI/Qwen3.8-27B-NVFP4`(dense FFN + 하이브리드 attention, NVFP4·FP8 혼합)이고 vLLM `--gpu-memory-utilization 0.92`, `--kv-cache-dtype=fp8` 을 쓴다.
> **근거 수준**
> - MIG 조각 크기·동작은 NVIDIA MIG User Guide / GPU Operator 기준이며 **RHOAI 3.5 미확인**이다.
> - 라우팅·llm-d 내용은 RHOAI 3.5 문서(문서명·절을 본문에 적었다)를 근거로 한다.
> - KV 용량, TTFT 배수 같은 수치는 **계산으로 추정한 값**이다. B300 실측 자료는 없다.

---

## 1. 현재 설정

### 1.1 GPU별 MIG 구성
| GPU | MIG | `2g.67gb` | `1g.67gb` | `1g.34gb` |
|---|---|---|---|---|
| GPU 0–1 | 켜짐 (혼합) | 1 | 1 | 4 |
| GPU 2–5 | 켜짐 | 3 | 1 | – |
| GPU 6–7 | 꺼짐 (통 GPU) | – | – | – |
| **합계** | | **14** | **6** | **8** |

조각 크기(B300 288GB): SM 7조각 · 메모리 8조각. `2g.67gb` = SM 2/7 · 67GB, `1g.67gb` = SM 1/7 · 67GB, `1g.34gb` = SM 1/7 · 34GB.

### 1.2 모델 배치
| 모델 | 업무 | 프로파일 × 복제본 | 정밀도 | 월 요청 | 서빙 |
|---|---|---|---|---|---|
| **Qwen3.8 27B** | Agent, OCR-VLM | `2g.67gb` × **11** | NVFP4 | 180만 | vLLM 0.28.0 · modelCar |
| **Qwen3.8 27B** | RAG | `1g.67gb` × **5** | NVFP4 | 90만 | vLLM 0.28.0 · modelCar |
| Qwen3-VL 8B 파인튜닝 | OCR-VLM | `1g.34gb` × 4 | FP8 | 54만 | vLLM 0.28.0 · modelCar |
| PaddleOCR | OCR | `1g.34gb` × 2 (파드당 워커 6) | – | 60만 | 앱 파드에 내장 |
| bge-m3 | 임베딩 | `1g.34gb` × 1 | – | 60만 | vLLM 0.28.0 · modelCar |
| bge-reranker-v2-m3 | 리랭커 | `1g.34gb` × 1 | – | 60만 | vLLM 0.28.0 · modelCar |
| GLM-5.3-Flash | 코딩, 복잡한 작업 | 통 GPU 2장 × 1 (GPU 6–7) | NVFP4 | 29.1만 | vLLM 0.28.0 · modelCar |

| 남는 조각 | `2g.67gb` 3 · `1g.67gb` 1 · `1g.34gb` 0 |
|---|---|

Qwen27B 는 모두 16개(2g ×11 + 1g.67 ×5)이고, 메모리로 치면 **GPU 4장 분량**이다.

### 1.3 업무별 특성 (고객 표 원문)
| 업무 | 세부 분류 | 평균 컨텍스트 |
|---|---|---|
| **Agent** | 요약, 프롬프트 기반 판단, tool 사용(소량, 월 10만 건 미만) | 5만 토큰 이하 |
| **OCR-VLM** | KIE(핵심 정보 추출), 필기 인식, DQA(문서 질의응답) | 8만 토큰 이하 |
| **RAG** | Agentic RAG(ReAct), 지식 검색(ReAct 없음) | 질의마다 다름 |

개발 테스트에서는 위 값보다 낮게 측정되었다고 한다.

### 1.4 고객이 밝힌 분할 이유와 미정 항목
| 구분 | 내용 |
|---|---|
| 분할 이유 | ① GPU 단위 이중화 ② 요청이 몰리는 RAG 를 Agent 와 분리 ③ GPU 8장에 OCR·임베딩까지 함께 배치 |
| 복제본 수 근거 | 10/29 가정: 월 226만 건 × 건당 2분 × 복제본당 동시 24건 → 약 19개. **2분은 실측값이 아님** |
| 기타 | 무중단 배포를 위해 유휴 조각을 남김. time-slicing 은 쓰지 않음 |
| **미정** | 피크 동시 요청 수, 요청당 입출력 토큰, 응답시간 목표, 점검·배포 중 허용 감소폭, B300 프로파일별 실측 |

### 1.5 현재 설정에서 눈에 띄는 점
- **단일 복제본**: bge-m3, 리랭커, GLM 은 복제본이 1개다. 해당 GPU 를 점검하거나 장애가 나면 그 서비스가 멈춘다. 임베딩이나 리랭커가 멈추면 RAG 전체가 멈춘다.
- **RAG 가 가장 작은 연산 조각에 있다**: `1g.67gb` 는 메모리는 `2g` 와 같지만 SM 은 절반이다. 월 요청 1만 건당 SM 조각 수는 Agent·OCR-VLM 0.12, RAG 0.056 이다.
- **노드가 1대**다. 노드를 재부팅하는 작업(OCP 업그레이드, 드라이버 교체, MIG 재분할)은 GPU 배치와 관계없이 전체 중단이다.

---

## 2. Qwen27B 기본 설정에서 에이전트가 모델을 호출하는 방식

**전제**: "기본 설정" = KServe RawDeployment InferenceService + Kubernetes Service. 별도 라우팅 계층은 없다.

```
 Agent 앱 ─────┐                                    ┌─▶ vLLM #1  (2g.67gb)  ┐
 OCR-VLM 앱 ───┼─▶ Service (ClusterIP) ─ OVN 선택 ─┼─▶ vLLM #2  (2g.67gb)  │ 풀 A: 11개
               │                                    └─▶ ... #11              ┘   prefix 캐시는 복제본마다 따로
 RAG 앱 ───────┴─▶ Service (ClusterIP) ─ OVN 선택 ─┬─▶ vLLM #1  (1g.67gb)  ┐
                                                    └─▶ ... #5               ┘ 풀 B: 5개
```

| 풀 | 업무 | 복제본 | 같은 세션의 다음 호출이 같은 복제본에 갈 확률 |
|---|---|---|---|
| A | Agent + OCR-VLM | `2g.67gb` × 11 | 약 1/11 (9%) |
| B | RAG | `1g.67gb` × 5 | 약 1/5 (20%) |

**업무 분류별 호출 패턴**
| 업무 | 세부 | 모델 호출 | 같은 컨텍스트를 반복 전송하는가 |
|---|---|---|---|
| Agent | 요약 | 대개 1회 | 아니오 |
| Agent | 판단, tool 사용 | **여러 단계**(ReAct: 생각 → tool → 결과 → 다음 단계) | **예. 단계마다 이전 대화를 통째로 다시 보냄** |
| OCR-VLM | KIE, DQA | 문서당 1회, 또는 필드·질문마다 여러 번 | 여러 번 묻는다면 **예**(같은 문서 이미지와 텍스트) |
| RAG | Agentic RAG(ReAct) | **여러 단계** | **예** |
| RAG | 지식 검색 | 1회 | 아니오(검색 청크가 질의마다 다름) |

**핵심**
- Service 는 연결마다 파드를 고른다(OVN-Kubernetes 로드밸런싱). **프롬프트 내용은 보지 않는다.** HTTP keep-alive 연결 단위로 고르므로 엄밀히는 라운드로빈이 아니다. 하지만 캐시 관점에서는 사실상 무작위다.
- vLLM 의 prefix 캐시(Automatic Prefix Caching)는 **복제본마다 따로** 있다. 복제본 #1 이 계산한 KV 를 복제본 #2 는 쓰지 못한다.
- 그래서 여러 단계 호출(Agent 판단·tool 사용, Agentic RAG, 같은 문서에 여러 번 질문하는 OCR-VLM)에서는 앞 단계의 KV 를 거의 재사용하지 못한다.

---

## 3. 프롬프트·컨텍스트에 따른 성능 영향 (KV 포함)

### 3.1 prefix 캐시가 히트하는 조건
1. **앞에서부터 똑같아야 한다.** 16토큰 블록 단위로 앞에서부터 해시해 비교한다. 중간이 한 글자라도 다르면 그 뒤는 모두 miss 다.
2. **고른 복제본 안에 아직 남아 있어야 한다.** KV 공간이 작으면 다른 요청에 밀려 빨리 사라진다.

라우팅은 2번에만 영향을 준다. 1번은 프롬프트 구성의 문제다.

### 3.2 유스케이스별 영향
| 유형 | 예 | 재사용되는 부분 | 복제본을 나눈 영향 | 고객 업무 |
|---|---|---|---|---|
| **A. 긴 공통 프롬프트 + 짧은 질의** | 시스템 프롬프트·tool 정의 10k + 질문 200토큰 | 공통 프롬프트(모든 요청이 공유) | **작음.** 잠시 지나면 모든 복제본에 캐시된다 | Agent 요약 |
| **B. 짧은 질의** | 공통 부분 거의 없음 | 없음 | 없음. prefill 이 싸서 상관없음 | – |
| **C. 세션 컨텍스트 반복 전송** | ReAct 루프, 같은 문서에 여러 번 질문 | 이전 단계까지의 대화·문서(그 세션만 씀) | **큼.** 이전 단계를 처리한 복제본에 다시 가야 히트 | Agent 판단·tool 사용, Agentic RAG, OCR-VLM 다회 질문 |
| **D. RAG 단발 질의** | 시스템 프롬프트 + 검색 청크 + 질문 | 시스템 프롬프트까지만 | 작음(A 와 같음) | 지식 검색 |

### 3.3 C 유형 예시 (Agent 1건, 8단계, 단계마다 컨텍스트 +10k)
캐시가 전혀 없으면 총 prefill 은 10k + 20k + … + 80k = **360k 토큰**이다.

| 라우팅 | 실제 계산하는 prefill | 히트율(토큰 기준) |
|---|---|---|
| 같은 복제본으로 고정 | 단계마다 새로 붙은 10k 만 → **80k** | 약 78% |
| 라운드로빈, 복제본 4개 | 1–4단계는 전부 계산. 5–8단계는 4단계 전에 남긴 부분만 재사용 → **260k** | 약 28% |
| 라운드로빈, 복제본 11개 (현재 풀 A) | 8단계가 모두 다른 복제본으로 감 → **약 360k** | **0% 에 가까움** |

캐시가 밀려나지 않는다고 가정한 값이다. 긴 입력은 prefill(연산)이 병목이므로 prefill 토큰 수가 그대로 TTFT 와 처리량에 반영된다.

### 3.4 KV 용량: MIG 조각이 작아 캐시가 빨리 밀려난다
**모델 구조** (`RedHatAI/Qwen3.8-27B-NVFP4` 의 `config.json`)
| 항목 | 값 | 의미 |
|---|---|---|
| FFN | dense (MoE 아님) | 토큰마다 27B 전체를 계산 |
| attention | 64층 = **linear attention 48층 + full attention 16층** (3:1) | KV 가 쌓이는 곳은 full attention 16층뿐 |
| full attention | KV head 4, head_dim 256 | 토큰당 KV = 2 × 16 × 4 × 256 × 1B(FP8) = **32 KiB** |
| linear attention | key head 16, value head 48, head_dim 128 | 요청마다 고정 크기 상태(BF16 기준 약 80MB, 추정). 토큰이 늘어도 커지지 않음 |
| 양자화 | MLP 대부분 NVFP4, attention·linear 투영과 마지막 8층 MLP 는 FP8, 비전 인코더·`lm_head` 는 미양자화 | 가중치는 NVFP4 만으로 계산한 값보다 크다 |
| KV 캐시 | FP8 | `--kv-cache-dtype=fp8` 과 일치 |

**KV 용량** (`--gpu-memory-utilization 0.92`)
| 프로파일 | KV 공간 | KV 토큰 (토큰당 32KiB) | 50k 요청 동시 | 80k 요청 동시 |
|---|---|---|---|---|
| `2g.67gb` (`1g.67gb` 도 메모리가 같아 동일) | **34.97 GiB (실측, vLLM 기동 로그)** | 약 115만 | 약 22건 | 약 14건 |
| 통 GPU | 약 218 GiB (추정) | 약 714만 | 약 140건 | 약 89건 |
| **GPU 1장 합계** | MIG(2g ×3 + 1g.67 ×1) 약 140 GiB vs 통 GPU 약 218 GiB | MIG 가 **약 36% 적다** | | |

- 실측 34.97 GiB 로 거꾸로 계산하면 인스턴스당 가중치 + 비KV 여유분은 약 27 GiB 다(67GB × 0.92 − 34.97). 통 GPU 값은 같은 비KV 크기(+여유 2 GiB)를 가정한 추정이다.
- KV 토큰 수는 KV 공간 ÷ 32KiB 로 계산한 상한이다. 하이브리드 모델은 linear attention 상태도 같은 메모리 풀에서 잡으므로 실제 값은 이보다 조금 작다. **vLLM 기동 로그의 `GPU KV cache size: … tokens` 와 `Maximum concurrency` 값으로 확정한다.**

**시사점**
- 가중치(약 22–24 GiB 추정)를 인스턴스마다 올리므로 GPU 1장에 4벌이 들어간다. 그래서 GPU 1장 기준 KV 공간이 통 GPU 보다 약 36% 적다.
- `2g.67gb` 하나는 약 115만 토큰이다. 50k–80k 요청 14–22건이 동시에 돌면 대부분 진행 중인 요청이 차지하므로, 끝난 세션의 블록은 오래 남지 않는다. 같은 복제본으로 다시 가더라도 앞 단계의 블록이 이미 밀려났을 수 있다.
- 결과적으로 현재 구성은 **히트 확률도 낮고(복제본 11개), 히트할 수 있는 시간도 짧다(조각당 캐시가 작음).** 통 GPU 는 진행 중인 요청을 빼고도 지난 세션 prefix 를 보관할 여유가 훨씬 크다.
- 처음 사이징의 "복제본당 동시 24건"은 50k 기준으로는 경계선(약 22건)이고, 80k 기준(약 14건)으로는 들어가지 않는다.

> **먼저 확인할 것: 이 모델에서 prefix caching 이 실제로 동작하는가**
> 하이브리드 모델은 KV 블록뿐 아니라 linear attention 층의 상태 스냅샷도 함께 저장해야 prefix 를 재사용할 수 있다. vLLM 0.28.0 에서 이 모델의 prefix caching 이 켜지는지, 어떤 단위로 동작하는지는 확인하지 못했다.
> 운영 파드에서 ① vLLM 기동 로그에 prefix caching 관련 경고나 비활성화 메시지가 있는지, ② `vllm:prefix_cache_hits` 가 0이 아닌지 본다.
> prefix caching 이 꺼져 있다면 이 문서 2–4장의 "라운드로빈으로 히트율이 떨어진다"는 논의는 **"재사용할 캐시 자체가 없다"**로 바뀐다.

### 3.5 prefill 연산: miss 1건의 비용이 MIG 에서 더 크다
- 요청 1건의 prefill 은 그 인스턴스의 SM 만 쓴다. 이론상 TTFT 는 통 GPU 대비 `2g` 가 약 3.5배, `1g` 가 약 7배다.
- B300 의 FP4 Tensor Core 로 NVFP4 prefill 은 빨라지지만, 위 비율은 그대로다.
- 그래서 캐시 miss 가 늘면 MIG 조각에서는 TTFT 가 더 크게 늘어난다. RAG(`1g.67gb`)가 가장 크게 영향을 받는다.

### 3.6 프롬프트 구성 주의 (라우팅과 무관하게 히트율을 0으로 만드는 원인)
- 시스템 프롬프트 맨 앞에 **현재 시각, 요청 ID, 사용자 이름**을 넣지 않는다. 넣으면 그 뒤 전체가 매번 miss 다.
- **고정된 내용은 앞에**(시스템 프롬프트 → tool 정의 → 문서), **바뀌는 내용은 뒤에**(질문) 둔다.
- RAG 검색 청크의 순서를 고정한다(같은 청크라도 순서가 바뀌면 miss).
- OCR-VLM 이미지도 해시로 캐시된다. 같은 문서를 여러 번 물을 때는 이미지를 같은 위치·같은 순서로 넣는다.

### 3.7 확인 방법
운영 환경에서 업무(ISVC)별 히트율을 본다. 메트릭: `vllm:prefix_cache_hits`, `vllm:prefix_cache_queries` (*Deploy models using Distributed Inference with llm-d* 13.9).
```promql
sum by (namespace, pod) (rate(vllm:prefix_cache_hits_total[10m]))
/ sum by (namespace, pod) (rate(vllm:prefix_cache_queries_total[10m]))
```
- 토큰 기준이라 A 유형이 많으면 전체 히트율이 높게 나온다. 반드시 **업무(풀)별로 나눠서** 본다.
- vLLM 버전에 따라 메트릭 이름에 `_total` 이 붙지 않을 수 있다.
- 고객에게 확인할 값: **Agent 1건당 모델 호출 수**(ReAct 단계 수), **OCR-VLM 문서당 질문 수**. 이 값이 작으면 라우팅으로 생기는 손해도 작다.

---

## 4. RawDeployment 사용 시 세션 제어 방안

| 방안 | 방법 | 앱 수정 | 효과 | 주의 |
|---|---|---|---|---|
| **업무 그룹별 ISVC 분리** | Agent-A, Agent-B, OCR-VLM, RAG 처럼 ISVC 를 나누고 앱이 그룹별 주소로 호출 | 호출 주소만 변경 | 그룹 안 복제본 수만큼만 확률이 오름(예: 1/11 → 1/3) | 세션 문제를 해결하지는 못함. 그룹끼리 남는 용량을 빌려 쓸 수 없음. 그룹마다 2개 이상이어야 이중화됨 |
| **세션 해시 – 앱 구현** | headless Service 로 파드 IP 목록을 받아, 앱이 `hash(세션 ID)` 로 파드를 골라 직접 호출(rendezvous hashing) | **필요** (세션 키 지정, 목록 갱신, 장애 시 재시도) | 같은 세션은 같은 복제본으로 → C 유형 히트 | kube-rbac-proxy(8443) 인증서가 Service 이름 기준이라 파드 IP 로 TLS 접속하면 검증 실패. 인증을 끄면 NetworkPolicy 로 호출자를 제한해야 함 |
| **세션 해시 – 프록시 구현** | Istio DestinationRule `consistentHash.httpHeaderName: x-session-id` | 헤더 하나 추가 | 위와 같음. 장애 시 재배정은 Envoy 가 함 | 요청이 Istio(사이드카·waypoint·Gateway)를 거쳐야 함. RawDeployment 를 mesh 에 넣는 구성은 **3.5 미확인** |
| `sessionAffinity: ClientIP` | Service 옵션 | 없음 | 호출하는 앱 파드 단위로 고정(세션 단위 아님) | Gateway·프록시를 거치면 출발지 IP 가 하나라 **모든 요청이 파드 1개로 몰림**. 비권장 |

```yaml
# 세션 해시(앱 구현)에 쓰는 headless Service: DNS 조회 결과가 Ready 파드 IP 목록이 된다
apiVersion: v1
kind: Service
metadata: {name: qwen27b-agent-pods, namespace: kbl-models}
spec:
  clusterIP: None
  selector: {serving.kserve.io/inferenceservice: qwen27b-agent}
  ports: [{name: http, port: 8080, targetPort: 8080}]
```

**공통 한계**
- 고정 라우팅이라 부하를 보지 않는다. 긴 세션이 한 복제본에 몰리면 그 복제본만 느려진다.
- MIG 조각은 캐시가 작아 고정해도 효과가 작다. **통 GPU 처럼 KV 가 큰 복제본과 함께 써야 의미가 있다.**

---

## 5. llm-d 대안

```
업무 앱 ─▶ 내부 전용 Gateway (ClusterIP, Envoy) ─ext_proc─▶ EPP: "이 prefix 는 파드 3번" ─▶ vLLM #3
```

| 항목 | 내용 | 근거 (RHOAI 3.5) |
|---|---|---|
| 지원 수준 | Distributed Inference with llm-d **GA** | *Release notes* |
| MaaS | **필요 없음.** MaaS 는 llm-d 위의 선택 계층(인증·구독·rate limit) | *Deploy models using Distributed Inference with llm-d* 1장(사전 조건에 MaaS 없음), MaaS 는 별도 문서 *Govern LLM access with models-as-a-service* |
| Gateway | **필요.** EPP 는 Gateway(Envoy)가 `ext_proc` 로 호출한다. 파드 Service 를 직접 부르면 EPP 를 거치지 않는다. 외부에 노출하지 않는 **ClusterIP Gateway** 로 둘 수 있다 | 같은 문서 12장(internal ClusterIP gateway 예시) |
| 캐시 인식 라우팅 | 기본 EPP 설정에 scorer 4종이 들어 있다: queue 2, kv-cache-utilization 2, **prefix-cache 3**, no-hit-lru 2. 캐시와 부하를 함께 보고, 앱 수정이나 세션 헤더가 필요 없다 | 같은 문서 10.1 |
| 폐쇄망 | 기본 hash 기반 `prefix-cache-scorer` 는 폐쇄망에서 동작. `precise-prefix-cache-scorer` 는 인터넷에서 tokenizer 를 받으므로 폐쇄망 사용 금지 | 같은 문서 10.1, 10.5 |
| 주의: EPP 우회 | 같은 Gateway listener 에 다른 HTTPRoute 가 붙으면 EPP 가 우회되고 **경고 없이 라운드로빈**이 된다 → llm-d 전용 Gateway·listener 를 둔다 | *Release notes* INFERENG-6962 |
| 인증 | `security.opendatahub.io/enable-auth` 로 켜고 끈다 | 같은 문서(llm-d 인증 설정) |
| RAG 풀 | 같은 풀에 넣고 Priority-based flow control(GA, `InferenceObjective`)로 우선순위를 나눈다. 풀을 나누면 캐시도 나뉜다 | *Release notes* |
| 배포 교체 | 대시보드 배포는 Recreate 가 기본(*Deploying models* 2.4 NOTE). *Release notes* 의 "Inference-aware pod lifecycle" 은 rolling update 중 요청을 끊지 않는다고 설명한다. **두 문서의 설명이 다르므로** 고객 환경에서 교체 방식을 확인한다 | *Deploying models* 2.4, *Release notes* |

**권고**
1. **1순위**: Qwen27B 를 통 GPU 4개(GPU 2–5)로 바꾸고 llm-d 풀 하나로 묶는다. RAG 도 같은 풀에 넣는다.
2. **2순위**: RawDeployment 를 유지해야 한다면 통 GPU 4개 + 세션 해시 라우팅(4장)을 쓴다.

---

## 6. 성능 모니터링 (Qwen27B)

"응답이 느려졌다"에서 시작해 원인을 좁혀 가는 순서로 본다. vLLM 메트릭 이름은 *Deploy models using Distributed Inference with llm-d* 13.9·17장 메트릭 표 기준이다(`vllm:` 접두사 생략).

### 6.1 지표
| 구분 | 지표 | 메트릭 | 해석 |
|---|---|---|---|
| **결과 (SLO)** | TTFT p50/p95/p99 | `time_to_first_token_seconds` | 긴 입력 업무의 체감 응답 |
| | ITL | `inter_token_latency_seconds` | 생성 속도 |
| | E2E 지연 | `e2e_request_latency_seconds` | 처음 사이징의 "건당 2분"을 실측으로 바꾸는 값 |
| | 처리량 | `request_success_total`, `prompt_tokens_total`, `generation_tokens_total` | 요청/s, 입력·출력 토큰/s |
| **TTFT 분해** | 대기 시간 | `request_queue_time_seconds` | 늘면 **용량 부족**(복제본·KV 부족으로 줄을 섬) |
| | prefill 시간 | `request_prefill_time_seconds` | 늘면 **긴 입력 + 캐시 miss + 작은 SM 조각** |
| | decode 시간 | `request_decode_time_seconds` | 늘면 출력이 길거나 메모리 대역폭 병목 |
| **입력 특성** | 요청당 입력·출력 토큰 분포 | `request_prompt_tokens`, `request_generation_tokens` | 평균 5만/8만이 실제로 그런지, p95 는 얼마인지 |
| | 종료 사유 | `request_success_total` 의 `finished_reason` | `length` 가 많으면 출력이 잘림, `abort` 가 많으면 클라이언트 타임아웃 |
| **prefix 캐시** | 히트율 (pod별·풀별) | `prefix_cache_hits_total` / `prefix_cache_queries_total` | 토큰 기준. 풀 A 가 낮고 Agent 가 여러 단계로 호출하면 라우팅 손해 |
| **KV 압박** | KV 사용률 | `kv_cache_usage_perc` | 계속 90% 이상이면 캐시가 금방 밀려남 |
| | 실행 중 / 대기 | `num_requests_running`, `num_requests_waiting` | running 이 작은데 waiting 이 쌓이면 KV 때문에 동시 처리가 막힘 |
| | 선점 | `num_preemptions_total` | **0보다 크면 KV 부족.** 요청을 쫓아냈다 다시 계산하므로 지연이 크게 늘어남 |
| **MIG 조각별 GPU** | SM 사용률 | `DCGM_FI_PROF_GR_ENGINE_ACTIVE` | RAG `1g.67gb` 가 계속 100% 근처면 연산 조각이 작은 것이 병목 |
| | Tensor Core 사용률 | `DCGM_FI_PROF_PIPE_TENSOR_ACTIVE` | prefill 이 연산을 실제로 채우는지 |
| | 메모리 대역폭 | `DCGM_FI_PROF_DRAM_ACTIVE` | 높으면 decode 대역폭 병목 → ITL 증가 |
| | 조각 메모리 | `DCGM_FI_DEV_FB_USED` | 조각별 점유 확인 |

MIG 조각은 `GPU_I_PROFILE`, `GPU_I_ID` 라벨로 구분한다. MIG 에서는 `DCGM_FI_DEV_GPU_UTIL` 이 나오지 않는다(NVIDIA DCGM 기준, **3.5 미확인**).

### 6.2 핵심 PromQL
```promql
# TTFT p95 (풀별)
histogram_quantile(0.95, sum by (le, model_name) (rate(vllm:time_to_first_token_seconds_bucket[5m])))

# prefix 캐시 히트율 (pod별)
sum by (pod) (rate(vllm:prefix_cache_hits_total[10m])) / sum by (pod) (rate(vllm:prefix_cache_queries_total[10m]))

# 선점 발생 (0보다 크면 KV 부족)
sum by (pod) (rate(vllm:num_preemptions_total[5m]))
```

### 6.3 운영 팁
- 풀 A(Agent·OCR-VLM)와 풀 B(RAG)의 `--served-model-name` 을 다르게 두면 `model_name` 라벨로 풀별로 나눠 볼 수 있다.
- TTFT ≈ 대기 + prefill 이다. **대기가 늘면 용량**(복제본·KV)을, **prefill 이 늘면 캐시·라우팅·조각 크기**를 본다.
