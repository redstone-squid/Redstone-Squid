"""Experimental pycrdt/Yrs text replication and selective undo for backend comparisons."""

from dataclasses import dataclass


@dataclass(frozen=True, slots=True)
class PycrdtChangeToken:
    deletions: bytes
    insertions: bytes

    def encode(self) -> bytes:
        size = len(self.deletions).to_bytes(4, "big")
        return size + self.deletions + self.insertions

    @classmethod
    def decode(cls, data: bytes) -> PycrdtChangeToken:
        size = int.from_bytes(data[:4], "big")
        return cls(data[4 : 4 + size], data[4 + size :])


@dataclass(frozen=True, slots=True)
class PycrdtPrepared:
    base: bytes | None
    update: bytes
    token: PycrdtChangeToken | None


class PycrdtTextBranch:
    def __init__(self, engine: PycrdtTextEngine) -> None:
        module = engine.module
        self._engine = engine
        self.text = module.Text()
        self.doc = module.Doc({"text": self.text}, client_id=engine.doc.client_id, skip_gc=True)
        self.doc.apply_update(engine.doc.get_update())
        self._base = engine.doc.get_state()
        self._undo = module.UndoManager(scopes=[self.text], capture_timeout_millis=60_000, timestamp=lambda: 0)

    def insert(self, index: int, value: str) -> None:
        # Yrs addresses UTF-8 bytes, while the comparison API uses Python string indices.
        text = self.snapshot()
        if not 0 <= index <= len(text):
            message = "Insertion index outside the text"
            raise IndexError(message)
        self.text.insert(len(text[:index].encode()), value)

    def delete(self, index: int, count: int) -> None:
        text = self.snapshot()
        if not 0 <= index <= index + count <= len(text):
            message = "Deletion range outside the text"
            raise IndexError(message)
        start = len(text[:index].encode())
        del self.text[start : start + len(text[index : index + count].encode())]

    def snapshot(self) -> str:
        return str(self.text)

    def prepare(self, base: object) -> PycrdtPrepared:
        if base != self._base or self._engine.version() != self._base:
            message = "pycrdt document changed after this branch was staged"
            raise RuntimeError(message)
        stack = self._undo.undo_stack
        token = None
        if stack:
            item = stack[-1]
            token = PycrdtChangeToken(item.deletions.encode(), item.insertions.encode())
        return PycrdtPrepared(self._base, self.doc.get_update(self._base), token)


class PycrdtTextEngine:
    """A standalone text adapter for backend comparison tests.

    This experimental engine does not implement the full ReplicationEngine document
    contract. Garbage collection stays disabled so retained deletion tokens can restore
    content after a checkpoint reload.
    """

    backend_id = "pycrdt-text-v1"

    def __init__(self) -> None:
        try:
            import pycrdt
        except ImportError as error:
            message = "install squid-replication[pycrdt] to use PycrdtTextEngine"
            raise RuntimeError(message) from error
        self.module = pycrdt
        self.text = pycrdt.Text()
        self.doc = pycrdt.Doc({"text": self.text}, skip_gc=True)

    def snapshot(self) -> str:
        return str(self.text)

    def version(self) -> bytes:
        return self.doc.get_state()

    def branch(self) -> PycrdtTextBranch:
        return PycrdtTextBranch(self)

    def apply(self, prepared: PycrdtPrepared) -> PycrdtChangeToken | None:
        if prepared.base is not None and prepared.base != self.version():
            message = "pycrdt document changed after this branch was prepared"
            raise RuntimeError(message)
        self.doc.apply_update(prepared.update)
        return prepared.token

    def prepare_remote(self, update: bytes) -> PycrdtPrepared:
        return PycrdtPrepared(None, update, None)

    def export_since(self, version: object | None = None) -> bytes:
        return self.doc.get_update(version if isinstance(version, bytes) else None)

    def plan_inverse(self, token: PycrdtChangeToken) -> PycrdtPrepared:
        branch = self.branch()
        module = self.module
        item = module.StackItem(
            # pycrdt's stub names the Rust `Doc`, but the runtime takes the Python wrapper --
            # see tests/test_real_backends.py::test_pycrdt_stack_item_groups_multiple_container_types.
            branch.doc,  # pyright: ignore[reportArgumentType]  # pyrefly: ignore[bad-argument-type]
            module.IdSet.decode(token.deletions),
            module.IdSet.decode(token.insertions),
        )
        undo = module.UndoManager(scopes=[branch.text], capture_timeout_millis=0, undo_stack=[item])
        if not undo.undo():
            message = "pycrdt could not apply the retained action token"
            raise RuntimeError(message)
        return PycrdtPrepared(self.version(), branch.doc.get_update(self.version()), None)
