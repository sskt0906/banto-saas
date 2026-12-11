"""取引先と契約条件の候補・確定（BR-01: 確定したものだけを真実とする）。"""
import pytest

from .helpers import (client, item, line, make_agent, make_client, make_owner,
                      reason_codes, submit_ok, terms)


def test_create_client_without_terms():
    owner = make_owner()
    r = client.post("/api/clients", json={"name": "条件なし取引先"},
                    headers=owner["headers"])
    assert r.status_code == 201
    assert r.json()["terms_versions"] == []
    assert r.json()["confirmed_terms_version"] is None


def test_create_client_with_terms_starts_unconfirmed():
    owner = make_owner()
    r = client.post("/api/clients", json={"name": "取引先", "terms": terms()},
                    headers=owner["headers"])
    assert r.status_code == 201
    assert len(r.json()["terms_versions"]) == 1
    assert r.json()["confirmed_terms_version"] is None


def test_unconfirmed_candidate_is_not_used_for_checking():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=False)
    agent = make_agent(owner)
    inv = submit_ok(agent, cid, "unconfirmed-1")
    # 候補の条件と一致していても、未確定なら品目は未知として要確認
    assert inv["verdict"] == "要確認"
    assert "unknown_item_code" in reason_codes(inv)


def test_confirmed_terms_are_used_for_checking():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=True)
    agent = make_agent(owner)
    assert submit_ok(agent, cid, "confirmed-1")["verdict"] == "PASS"


def test_adding_candidate_does_not_erase_confirmed_terms():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=True)  # 単価5,000円を確定
    agent = make_agent(owner)
    r = client.post(f"/api/clients/{cid}/terms",
                    json=terms([item(price=6000)]), headers=owner["headers"])
    assert r.status_code == 201
    assert r.json()["confirmed_terms_version"] == 1
    assert len(r.json()["terms_versions"]) == 2
    # 判定は確定版（5,000円）のまま。候補（6,000円）では判定しない
    assert submit_ok(agent, cid, "candidate-keep-1")["verdict"] == "PASS"
    inv = submit_ok(agent, cid, "candidate-keep-2", lines=[line(price=6000)],
                    period=("2027-01-01", "2027-01-31"))
    assert inv["verdict"] == "FAIL"
    assert "unit_price_mismatch" in reason_codes(inv)


def test_confirming_new_version_switches_checking_terms():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=True)
    agent = make_agent(owner)
    client.post(f"/api/clients/{cid}/terms", json=terms([item(price=6000)]),
                headers=owner["headers"])
    r = client.post(f"/api/clients/{cid}/confirm-terms", json={"version": 2},
                    headers=owner["headers"])
    assert r.status_code == 200 and r.json()["confirmed_terms_version"] == 2
    inv = submit_ok(agent, cid, "switch-1", lines=[line(price=6000)])
    assert inv["verdict"] == "PASS"
    inv = submit_ok(agent, cid, "switch-2", lines=[line(price=5000)],
                    period=("2027-01-01", "2027-01-31"))
    assert inv["verdict"] == "FAIL"


@pytest.mark.parametrize("version", [0, -1, 2, 99])
def test_confirm_nonexistent_version_is_422(version):
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=False)
    r = client.post(f"/api/clients/{cid}/confirm-terms",
                    json={"version": version}, headers=owner["headers"])
    assert r.status_code == 422


def test_confirm_terms_of_other_users_client_is_404():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=False)
    other = make_owner()
    r = client.post(f"/api/clients/{cid}/confirm-terms", json={"version": 1},
                    headers=other["headers"])
    assert r.status_code == 404


def test_add_terms_to_other_users_client_is_404():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=True)
    other = make_owner()
    r = client.post(f"/api/clients/{cid}/terms", json=terms(),
                    headers=other["headers"])
    assert r.status_code == 404


@pytest.mark.parametrize("client_id", [999999999])
def test_terms_operations_on_nonexistent_client_are_404(client_id):
    owner = make_owner()
    assert client.post(f"/api/clients/{client_id}/terms", json=terms(),
                       headers=owner["headers"]).status_code == 404
    assert client.post(f"/api/clients/{client_id}/confirm-terms",
                       json={"version": 1},
                       headers=owner["headers"]).status_code == 404


def test_list_clients_shows_only_own():
    owner = make_owner()
    make_client(owner, terms(), name="自分の取引先")
    other = make_owner()
    make_client(other, terms(), name="他人の取引先")
    names = [c["name"] for c in
             client.get("/api/clients", headers=owner["headers"]).json()]
    assert names == ["自分の取引先"]


@pytest.mark.parametrize("bad_terms", [
    terms([item(rate=5)]),                       # 税率は0/8/10だけ
    terms([item(limit="abc")]),                  # 数量上限が数値でない
    terms([item(limit="NaN")]),
    terms([item(limit="-1")]),
    terms([item(valid_from="garbage")]),         # 有効期間が日付でない
    terms([item(valid_to="2026-13-40")]),
    terms([item(valid_from="2026-12-31", valid_to="2026-12-01")]),  # 逆転
    terms([item(code="")]),
    terms([item(price=100_000_000)]),            # 金額上限
])
def test_invalid_terms_candidate_is_422(bad_terms):
    owner = make_owner()
    r = client.post("/api/clients", json={"name": "取引先", "terms": bad_terms},
                    headers=owner["headers"])
    assert r.status_code == 422


def test_invalid_terms_candidate_addition_is_422_and_keeps_versions():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=True)
    r = client.post(f"/api/clients/{cid}/terms",
                    json=terms([item(valid_from="garbage")]),
                    headers=owner["headers"])
    assert r.status_code == 422
    listed = client.get("/api/clients", headers=owner["headers"]).json()
    assert len(listed[0]["terms_versions"]) == 1
    assert listed[0]["confirmed_terms_version"] == 1


# ---------- AIによる契約条件候補の提出（FR-01） ----------

def test_agent_can_submit_terms_candidate_without_overwriting_confirmed():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=True)  # 5,000円を確定
    agent = make_agent(owner)
    r = client.post(f"/api/agent/clients/{cid}/terms",
                    json=terms([item(price=6000)]), headers=agent["headers"])
    assert r.status_code == 201, r.text
    assert r.json()["candidate_version"] == 2
    assert r.json()["confirmed_terms_version"] == 1  # 確定版はそのまま
    # 判定は確定版（5,000円）のまま。候補（6,000円）では判定しない
    assert submit_ok(agent, cid, "ai-candidate-1")["verdict"] == "PASS"
    # 持主が確定して初めて判定に使われる
    r = client.post(f"/api/clients/{cid}/confirm-terms",
                    json={"version": 2}, headers=owner["headers"])
    assert r.status_code == 200
    inv = submit_ok(agent, cid, "ai-candidate-2", lines=[line(price=6000)],
                    period=("2027-01-01", "2027-01-31"))
    assert inv["verdict"] == "PASS"


def test_agent_terms_candidate_for_other_users_client_is_404():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=True)
    other = make_owner()
    agent = make_agent(other)
    r = client.post(f"/api/agent/clients/{cid}/terms",
                    json=terms(), headers=agent["headers"])
    assert r.status_code == 404


def test_agent_cannot_confirm_terms():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=False)
    agent = make_agent(owner)
    r = client.post(f"/api/clients/{cid}/confirm-terms",
                    json={"version": 1}, headers=agent["headers"])
    assert r.status_code == 401
    # 候補提出の経路から確定もできない（確定版は未確定のまま）
    r = client.post(f"/api/agent/clients/{cid}/terms",
                    json=terms(), headers=agent["headers"])
    assert r.status_code == 201
    assert r.json()["confirmed_terms_version"] is None


def test_agent_terms_candidate_invalid_terms_is_422():
    owner = make_owner()
    cid = make_client(owner, terms(), confirm=True)
    agent = make_agent(owner)
    bad = terms([item()])
    bad["items"][0]["tax_rate"] = 5
    r = client.post(f"/api/agent/clients/{cid}/terms",
                    json=bad, headers=agent["headers"])
    assert r.status_code == 422
