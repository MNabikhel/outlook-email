"""CloseDesk's addresses, each made ready the first time it is asked for. There are more than a hundred and fifty, and
making them all ready took a third of the time CloseDesk needed to open; a page asks for a few."""

from __future__ import annotations

from typing import Any

from fastapi.routing import APIRoute
from starlette.routing import compile_path, get_name


class QuickRoute(APIRoute):
    """FastAPI's route (``route_class``), knowing only what finds the one an address is for until it is that one."""

    def __init__(self, path: str, endpoint: Any, **given: Any) -> None:
        self._given = given
        self.path, self.endpoint, self.name = path, endpoint, given.get("name") or get_name(endpoint)
        self.methods = {method.upper() for method in given.get("methods") or ["GET"]}
        self.path_regex, self.path_format, self.param_convertors = compile_path(path)

    def __getattr__(self, name: str) -> Any:
        # Asked only for what isn't there yet: from the first such question on, the route is FastAPI's own.
        given = vars(self).pop("_given", None)
        if given is None:
            raise AttributeError(name)
        super().__init__(self.path, self.endpoint, **given)
        return getattr(self, name)
