"""Fixture issuer. The authenticated gateway must establish the request principal."""
import json
import math

from supervisor.grants import Budget, Denied, _SCHEMA, _units


def _time(value):
    if type(value) not in (int, float) or not math.isfinite(value):
        raise Denied("trusted finite time required")
    return value


def _keys(values):
    if not isinstance(values, (tuple, list, set, frozenset)) or not values:
        raise Denied("nonempty key collection required")
    if not all(isinstance(value, str) and value.strip() for value in values):
        raise Denied("invalid resource or operation key")
    return set(values)


class Dispatcher:
    def __init__(self, ledger, acl, signer, clock):
        self.ledger, self.acl, self.signer, self.clock = ledger, acl, signer, clock
        self.ledger.db.executescript(_SCHEMA)

    def issue(self, request, proposal):
        fields = ("principal", "channel", "message_id", "command_id", "goal")
        if not all(isinstance(request.get(k), str) and request[k].strip() for k in fields):
            raise Denied("verified principal and request identifiers required")
        principal, channel, message_id, command_id, goal = (request[k] for k in fields)
        with self.ledger._transaction():
            rule = self.acl(principal)
            if not rule or rule.get("revoked"):
                raise Denied("actor has no current permissions")
            now = _time(self.clock())
            if request.get("policy") != rule["policy"] or proposal.get("policy") != rule["policy"]:
                raise Denied("stale policy")
            resources = _keys(proposal.get("resources"))
            operations = _keys(proposal.get("operations"))
            host, limit, deadline = proposal.get("host"), _units(proposal.get("limit")), _time(proposal.get("deadline"))
            if (resources != _keys(request.get("resources")) or not resources <= rule["resources"]
                    or not operations <= (_keys(request.get("operations")) & rule["operations"])
                    or host not in (rule["hosts"] & _keys(request.get("hosts")))
                    or limit > min(_units(request["limit"]), _units(rule["limit"]))
                    or not now < deadline <= _time(request.get("deadline"))):
                raise Denied("proposal exceeds current request or principal permissions")
            revision = request.get("goal_revision")
            if type(revision) is not int or revision < 1:
                raise Denied("goal revision required")
            request_limit = _units(request["limit"])
            binding = {
                "resources": sorted(resources), "operations": sorted(operations),
                "host": host, "limit": limit, "expires": deadline, "policy": rule["policy"],
                "goal_revision": revision,
            }

            def attach(assignment):
                budget = Budget.__new__(Budget)
                budget._initialize(self.ledger, assignment["id"], request_limit)
                budget._allocate(host, limit)
                claims = binding | {"principal": principal, "work": assignment["id"],
                                    "generation": assignment["generation"]}
                signature = self.signer(dict(claims))
                if not isinstance(signature, str) or not signature:
                    raise Denied("issuer did not return a signature")
                return assignment | {"grant": {"claims": claims, "signature": signature}}

            payload = json.dumps([goal, binding, request_limit, sorted(request["hosts"]),
                                  sorted(request["operations"]), request["deadline"]], sort_keys=True)
            return self.ledger._submit(principal, channel, message_id, command_id, goal,
                                       host, sorted(resources), payload, attach)
