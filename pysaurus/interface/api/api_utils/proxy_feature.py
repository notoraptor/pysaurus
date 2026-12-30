import inspect
from collections.abc import Callable
from types import FunctionType
from typing import Any

import filedial
import pyperclip


class ProxySignatureError(Exception):
    """A proxied method's signature could not be introspected."""


class ProxyFeature:
    __slots__ = ("proxy",)

    def __init__(self, getter: Callable[[], Any], method: FunctionType, returns=False):
        self.proxy = (getter, method, returns)

    def __call__(self, *args):
        getter, method, returns = self.proxy
        ret = getattr(getter(), method.__name__)(*args)
        return ret if returns else None

    def __str__(self):
        _, method, returns = self.proxy
        return self.info_signature(method, returns)

    def get_signature(self) -> inspect.Signature:
        _, method, _returns = self.proxy
        return inspect.signature(method)

    @classmethod
    def info_signature(cls, method, returns) -> str:
        try:
            ms = inspect.signature(method)
            ret_ann = ms.return_annotation
            ret_accounted = ""
            if ret_ann is ms.empty:
                ret_ann = "undefined"
                if returns:
                    ret_accounted = " (returned)"
            elif not returns and ret_ann is not None:
                ret_accounted = " (ignored)"
            return f"{method.__qualname__} -> {ret_ann}" + ret_accounted
        except Exception as exc:
            raise ProxySignatureError(method) from exc


class FromDb(ProxyFeature):
    __slots__ = ()

    def __init__(self, api, method, returns=False):
        super().__init__(getter=lambda: api.database, method=method, returns=returns)


class FromApp(ProxyFeature):
    __slots__ = ()

    def __init__(self, api, method, returns=False):
        super().__init__(getter=lambda: api.application, method=method, returns=returns)


class FromTk(ProxyFeature):
    __slots__ = ()

    def __init__(self, method, returns=False):
        super().__init__(getter=lambda: filedial, method=method, returns=returns)


class FromPyperclip(ProxyFeature):
    __slots__ = ()

    def __init__(self, method, returns=False):
        super().__init__(getter=lambda: pyperclip, method=method, returns=returns)


class FromOps(ProxyFeature):
    __slots__ = ()

    def __init__(self, api, method, returns=False):
        super().__init__(
            getter=lambda: api.database.ops, method=method, returns=returns
        )


class FromAlgo(ProxyFeature):
    __slots__ = ()

    def __init__(self, api, method, returns=False):
        # Go through the property so a backend that overrides `algos` with an
        # optimized subclass (e.g. SaurusDatabaseAlgorithms) is not bypassed.
        super().__init__(
            getter=lambda: api.database.algos, method=method, returns=returns
        )
