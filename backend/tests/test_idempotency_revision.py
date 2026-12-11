"""冪等キーと修正案の束（FR-02、FR-04、基本設計の異常13）。"""
from .helpers import (approve, client, issue, line, make_agent, make_client,
                      make_owner, setup, submit, submit_ok, terms)


def test_replay_returns_existing_without_new_row():
    owner, cid, agent = setup()
    first = submit_ok(agent, cid, "replay-1")
    second = submit_ok(agent, cid, "replay-1")
    assert second["id"] == first["id"] and second["replayed"] is True
    inbox = client.get("/api/inbox", headers=owner["headers"]).json()
    assert len(inbox["invoices"]) == 1


def test_same_key_different_period_is_409():
    _owner, cid, agent = setup()
    submit_ok(agent, cid, "diff-body-1")
    r = submit(agent, cid, "diff-body-1", period=("2027-01-01", "2027-01-31"))
    assert r.status_code == 409


def test_same_key_different_claimed_is_409():
    _owner, cid, agent = setup()
    submit_ok(agent, cid, "diff-body-2")
    assert submit(agent, cid, "diff-body-2", claimed=1).status_code == 409


def test_same_key_different_agent_same_owner_is_allowed():
    owner, cid, agent = setup()
    agent2 = make_agent(owner, name="もう一つのエージェント")
    first = submit_ok(agent, cid, "shared-key")
    second = submit_ok(agent2, cid, "shared-key",
                       period=("2027-01-01", "2027-01-31"))
    assert second["id"] != first["id"] and second["replayed"] is False


def test_same_key_different_owner_is_allowed():
    _owner, cid, agent = setup()
    submit_ok(agent, cid, "shared-key-owner")
    _other, other_cid, other_agent = setup()
    inv = submit_ok(other_agent, other_cid, "shared-key-owner")
    assert inv["verdict"] == "PASS" and inv["replayed"] is False


def test_submit_without_group_creates_new_group_version1():
    _owner, cid, agent = setup()
    first = submit_ok(agent, cid, "new-group-1")
    second = submit_ok(agent, cid, "new-group-2",
                       period=("2027-01-01", "2027-01-31"))
    assert first["proposal_group_id"] != second["proposal_group_id"]
    assert first["version"] == 1 and first["revision_count"] == 0
    assert second["version"] == 1 and second["revision_count"] == 0


def test_revision_of_nonexistent_group_is_404():
    _owner, cid, agent = setup()
    r = submit(agent, cid, "rev-nonexistent", group="0" * 32)
    assert r.status_code == 404


def test_revision_of_other_agents_group_is_404():
    owner, cid, agent = setup()
    failed = submit_ok(agent, cid, "rev-other-1", lines=[line(price=5500)])
    agent2 = make_agent(owner, name="別のエージェント")
    r = submit(agent2, cid, "rev-other-2", group=failed["proposal_group_id"])
    assert r.status_code == 404


def test_revision_of_other_owners_group_is_404():
    _owner, cid, agent = setup()
    failed = submit_ok(agent, cid, "rev-other-owner-1", lines=[line(price=5500)])
    _other, other_cid, other_agent = setup()
    r = submit(other_agent, other_cid, "rev-other-owner-2",
               group=failed["proposal_group_id"])
    assert r.status_code == 404


def test_revision_of_pending_invoice_is_409():
    _owner, cid, agent = setup()
    pending = submit_ok(agent, cid, "rev-pending-1")
    assert pending["status"] == "pending"
    r = submit(agent, cid, "rev-pending-2", group=pending["proposal_group_id"])
    assert r.status_code == 409


def test_revision_of_issued_invoice_is_409():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "rev-issued-1")
    r = submit(agent, cid, "rev-issued-2", group=issued["proposal_group_id"])
    assert r.status_code == 409


def test_revision_version_and_count_are_decided_by_server():
    _owner, cid, agent = setup()
    failed = submit_ok(agent, cid, "rev-server-1", lines=[line(price=5500)])
    # クライアントが版や修正回数を指定しても無視され、サーバーが決める
    revised = submit_ok(agent, cid, "rev-server-2",
                        group=failed["proposal_group_id"],
                        extra={"version": 99, "revision_count": 0,
                               "status": "issued", "verdict": "PASS"})
    assert revised["version"] == 2
    assert revised["revision_count"] == 1
    assert revised["status"] == "pending" and revised["verdict"] == "PASS"


def test_revision_after_human_return_is_accepted():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "rev-human-1")
    r = client.post(f"/api/invoices/{inv['id']}/return",
                    json={"reason": "数量を見直してください"},
                    headers=owner["headers"])
    assert r.json()["status"] == "returned"
    revised = submit_ok(agent, cid, "rev-human-2", lines=[line(qty="9")],
                        group=inv["proposal_group_id"])
    assert revised["version"] == 2 and revised["verdict"] == "PASS"


def test_caught_yen_counted_once_per_group():
    owner, cid, agent = setup()
    first = submit_ok(agent, cid, "caught-once-1", lines=[line(price=5500)])
    assert first["caught_yen"] == 5000
    # 2回目のFAIL（差額はもっと大きい）でも捕まえた金額は積み増さない
    second = submit_ok(agent, cid, "caught-once-2", lines=[line(price=6000)],
                       group=first["proposal_group_id"])
    assert second["verdict"] == "FAIL" and second["caught_yen"] == 0
    inbox = client.get("/api/inbox", headers=owner["headers"]).json()
    assert inbox["caught_yen"] == 5000


def test_correction_invoice_links_to_voided_original():
    owner, cid, agent = setup()
    issued = issue(owner, agent, cid, "correction-1")
    client.post(f"/api/invoices/{issued['id']}/void",
                json={"reason": "金額の誤り"}, headers=owner["headers"])
    corrected = submit_ok(agent, cid, "correction-2",
                          replaces_id=issued["id"])
    assert corrected["replaces_id"] == issued["id"]
    assert corrected["proposal_group_id"] != issued["proposal_group_id"]


def test_agent_submit_rate_limit_is_429():
    _owner, cid, agent = setup()
    # 1分間に60回まで。61回目は429になる
    for i in range(60):
        r = submit(agent, cid, f"rate-{i}", lines=[line(price=5500)])
        assert r.status_code == 201, r.text
    assert submit(agent, cid, "rate-60",
                  lines=[line(price=5500)]).status_code == 429


def test_revision_from_hold_is_rejected_until_released():
    owner, cid, agent = setup()
    inv = submit_ok(agent, cid, "rev-hold-0", lines=[line(price=5500)])
    group = inv["proposal_group_id"]
    for i in range(1, 5):
        inv = submit_ok(agent, cid, f"rev-hold-{i}", lines=[line(price=5500)],
                        group=group)
    assert inv["status"] == "hold" and inv["revision_count"] == 4
    # 保留中は409で拒否される
    r = submit(agent, cid, "rev-hold-5", group=group)
    assert r.status_code == 409
    # 持主が保留を解除すれば、次の修正1回は提出できる
    from .helpers import client
    r = client.post(f"/api/invoices/{inv['id']}/release-hold",
                    json={"reason": "修正を許可する"}, headers=owner["headers"])
    assert r.status_code == 200 and r.json()["status"] == "returned"
    revised = submit_ok(agent, cid, "rev-hold-6", group=group)
    assert revised["verdict"] == "PASS"
    assert revised["status"] == "pending" and revised["revision_count"] == 5
