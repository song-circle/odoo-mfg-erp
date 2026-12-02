"""Odoo 외부 API(JSON-RPC) 연결. 이관한 레코드는 외부 ID(legacy.<종류>_<옛 코드>)로 찾아서 다시 돌려도 중복이 생기지 않는다.

XML-RPC가 아니라 JSON-RPC를 쓰는 이유: 재고 반영(action_apply_inventory)처럼 None을 돌려주는 메서드를
XML-RPC는 응답으로 못 보낸다("cannot marshal None"). 메서드는 이미 실행된 뒤라 성공인지 알 수 없게 된다.
"""
import json
import urllib.request

MODULE = "legacy"


class OdooError(Exception):
    pass


class Odoo:
    def __init__(self, url, db, login, password):
        self.url, self.db, self.password = url, db, password
        self.uid = self._rpc("common", "authenticate", db, login, password, {})
        if not self.uid:
            raise SystemExit(f"Odoo 로그인 실패: {url} db={db} user={login}")
        self._xids = None

    def _rpc(self, service, method, *args):
        body = json.dumps({"jsonrpc": "2.0", "method": "call", "id": 1,
                           "params": {"service": service, "method": method, "args": list(args)}}).encode()
        req = urllib.request.Request(f"{self.url}/jsonrpc", body, {"Content-Type": "application/json"})
        with urllib.request.urlopen(req, timeout=120) as res:
            out = json.load(res)
        if out.get("error"):
            err = out["error"].get("data", {})
            raise OdooError(err.get("message") or out["error"].get("message"))
        return out.get("result")  # None을 돌려주는 메서드는 result 키가 없다

    def call(self, model, method, *args, **kw):
        return self._rpc("object", "execute_kw", self.db, self.uid, self.password, model, method, list(args), kw)

    # 외부 ID -------------------------------------------------------------
    def xids(self):
        if self._xids is None:
            rows = self.call("ir.model.data", "search_read", [("module", "=", MODULE)], fields=["name", "model", "res_id"])
            self._xids = {r["name"]: (r["model"], r["res_id"]) for r in rows}
        return self._xids

    def find(self, name):
        hit = self.xids().get(name)
        return hit[1] if hit else None

    def upsert(self, name, model, vals, context=None):
        """외부 ID가 있으면 write, 없으면 create 후 외부 ID 등록. (id, 새로 만들었는지)를 돌려준다."""
        rid = self.find(name)
        kw = {"context": context} if context else {}
        if rid:
            self.call(model, "write", [rid], vals, **kw)
            return rid, False
        rid = self.call(model, "create", vals, **kw)
        self.call("ir.model.data", "create", {"module": MODULE, "name": name, "model": model, "res_id": rid, "noupdate": True})
        self.xids()[name] = (model, rid)
        return rid, True

    def ids_of(self, prefix):
        return {name[len(prefix):]: rid for name, (_, rid) in self.xids().items() if name.startswith(prefix)}
