"""Experimental selector typing for P0/P1, derived from frozen graph key edges."""
import json

from ef4.core import UNK
from ef4.fuzz import _key_str
from scope_cancel_guard import CancelBranchGuard


class TypedCancelBranchGuard(CancelBranchGuard):
    def __init__(self, *args, **kwargs):
        super().__init__(*args, **kwargs)
        classes = {}
        for edge in self.g.data.get("key_edges", []):
            classes.setdefault((edge["consumer"], edge["param"]), set()).add(edge["cls"])
        self._resource_classes = {key: next(iter(values)) for key, values in classes.items() if len(values) == 1}
        self._selector_tool = None

    def _sel_get(self, args):
        if self._selector_tool is None:
            return super()._sel_get(args)
        def get(param, field):
            if field != "status":
                return super(TypedCancelBranchGuard, self)._sel_get(args)(param, field)
            resource_class = self._resource_classes.get((self._selector_tool, param))
            if resource_class is None:
                return super(TypedCancelBranchGuard, self)._sel_get(args)(param, field)
            key = _key_str(args.get(param))
            if key is None:
                return UNK
            values = {json.dumps(fields[field], default=str)
                      for record_key, fields in self.ledger.recs.get(resource_class, {}).items()
                      if record_key == key and field in fields}
            return json.loads(values.pop()) if len(values) == 1 else UNK

        return get

    def decide(self, tool, args):
        previous = self._selector_tool
        self._selector_tool = tool
        try:
            return super().decide(tool, args)
        finally:
            self._selector_tool = previous
