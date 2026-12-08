"""MaaS gateway Service 직접 호출 테스트 (워크벤치 터미널·노트북)

router·Route 를 거치지 않고 gateway Service 로 연결한다. Host·SNI 는 maas.apps.<도메인> 을 그대로 쓴다
(gateway listener·인증서가 그 호스트명용이라 Service 이름으로 부르면 TLS 단계에서 실패한다).
설명: ../maas 내부 직접호출.md

실행:  python maas_gateway_direct_test.py
환경 변수 (모두 선택):
  MAAS_HOST    MaaS 호스트명            (기본: maas.apps.rhoai-35.edwin.home)
  MAAS_GW_SVC  gateway Service DNS 이름 (기본: maas-default-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local)
               확인: oc get svc -n openshift-ingress -l gateway.networking.k8s.io/gateway-name=maas-default-gateway
  MAAS_CA      인그레스 인증서 CA 파일. 없으면 인증서 검증을 생략한다 (시험용)
  MAAS_DIRECT  1(기본)=gateway Service 직접, 0=DNS 그대로(router 경유) — 두 경로 비교용
  MAAS_MODEL   시험할 모델 id. 없으면 /v1/models 의 첫 번째
  MAAS_KEY     API 키. 없으면 입력받는다 (화면에 표시·저장하지 않음)
"""
import getpass
import json
import os
import socket

import requests
import urllib3

MAAS_HOST = os.environ.get("MAAS_HOST", "maas.apps.rhoai-35.edwin.home")
GW_SVC = os.environ.get("MAAS_GW_SVC", "maas-default-gateway-data-science-gateway-class.openshift-ingress.svc.cluster.local")
VERIFY = os.environ.get("MAAS_CA") or False
DIRECT = os.environ.get("MAAS_DIRECT", "1") == "1"
BASE = "https://" + MAAS_HOST

if not VERIFY:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# maas.apps 의 DNS 만 gateway Service 로 바꾼다 (파드 hostAliases 와 같은 효과). URL·Host·SNI 는 그대로
_getaddrinfo = socket.getaddrinfo


def _direct_getaddrinfo(host, *args, **kwargs):
    if DIRECT and host == MAAS_HOST:
        host = GW_SVC
    return _getaddrinfo(host, *args, **kwargs)


socket.getaddrinfo = _direct_getaddrinfo


def call(method, path, key=None, **kwargs):
    headers = {"Authorization": "Bearer " + key} if key else {}
    return requests.request(method, BASE + path, headers=headers, verify=VERIFY, timeout=120, **kwargs)


results = []


def check(name, ok, detail=""):
    results.append(ok)
    print(f"[{'OK' if ok else 'XX'}] {name} {detail}")


def main():
    target = GW_SVC if DIRECT else MAAS_HOST
    ip = _getaddrinfo(target, 443)[0][4][0]
    print(f"경로: {'gateway Service 직접' if DIRECT else 'DNS 그대로 (router 경유)'} — {MAAS_HOST} → {target} ({ip})\n")

    key = os.environ.get("MAAS_KEY") or getpass.getpass("MaaS API 키: ")

    # 1) 키 없이 → 401 (gateway 인증이 동작)
    r = call("GET", "/v1/models")
    check("키 없음 → 401", r.status_code == 401, f"({r.status_code})")

    # 2) 틀린 키 → 401/403
    r = call("GET", "/v1/models", key="sk-oai-invalid")
    check("틀린 키 → 401/403", r.status_code in (401, 403), f"({r.status_code})")

    # 3) 모델 목록 → 200
    r = call("GET", "/v1/models", key=key)
    models = [m["id"] for m in r.json().get("data", [])] if r.ok else []
    check("모델 목록 → 200", r.ok and bool(models), f"({r.status_code}) {models}")
    if not models:
        return
    model = os.environ.get("MAAS_MODEL", models[0])

    body = {
        "model": model,
        "messages": [{"role": "user", "content": "종신보험이 뭐야? 한 문장으로."}],
        "max_tokens": 100,
        "chat_template_kwargs": {"enable_thinking": False},   # Qwen3 thinking 끄기 (다른 모델은 무시됨)
    }

    # 4) 채팅 (비스트리밍)
    r = call("POST", "/v1/chat/completions", key=key, json=body)
    if r.ok and r.content:
        data = r.json()
        check("채팅 비스트리밍 → 200", True, f"usage={data.get('usage')}")
        print("   ", data["choices"][0]["message"]["content"].strip()[:200])
    else:
        # 고객사 MaaS 비스트리밍 빈 본문 이슈도 여기서 드러난다 (200 + 빈 본문)
        check("채팅 비스트리밍 → 200", False, f"({r.status_code}) 본문 {len(r.content)} bytes")

    # 5) 채팅 (스트리밍)
    text, chunks = "", 0
    with call("POST", "/v1/chat/completions", key=key, json={**body, "stream": True}, stream=True) as r:
        for line in r.iter_lines(decode_unicode=True):
            if not line or not line.startswith("data: ") or line == "data: [DONE]":
                continue
            choices = json.loads(line[6:]).get("choices") or []
            if choices:
                chunks += 1
                text += (choices[0].get("delta") or {}).get("content") or ""
        check("채팅 스트리밍 → 200", r.ok and chunks > 0, f"({r.status_code}) 청크 {chunks}개")
    print("   ", text.strip()[:200])

    print(f"\n{'모두 OK' if all(results) else 'XX ' + str(results.count(False)) + '건'}")


if __name__ == "__main__":
    main()
