"""Regression tests for Linux OpenSSL truststore O(N^2) capath scan / 100% CPU hang.

On Linux with OpenSSL 3.0-3.3 (e.g. Debian 12 Bookworm / Ubuntu 22.04-24.04),
truststore._openssl._configure_context() calls ctx.set_default_verify_paths()
on every wrap_bio() / wrap_socket() call. OpenSSL < 3.4 appends a duplicate
default CApath entry to X509_LOOKUP_store on each call without deduplication,
causing every subsequent TLS handshake against servers with intermediate CAs to
scan /usr/lib/ssl/certs N times (O(N^2) total opendir/getdents64 syscalls) on
aiohttp's long-lived shared SSLContext.
"""

from __future__ import annotations

import ast
import gc
import os
import socket
import ssl
import threading
import types
import weakref
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import aiohttp.connector
import pytest
import truststore
import truststore._api as truststore_api
import truststore._openssl as truststore_openssl


PROJECT_ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def linux_truststore_env(monkeypatch, tmp_path):
    """Simulate Linux OpenSSL truststore backend with a Debian-style capath."""
    capath = tmp_path / "certs"
    capath.mkdir()
    # Hashed cert filename matching Debian/Ubuntu /usr/lib/ssl/certs entries.
    (capath / "002c0b4f.0").write_text("", encoding="utf-8")

    # Restore real OpenSSL backend functions before and after each test.
    orig_openssl_configure = truststore_openssl._configure_context
    orig_api_configure = truststore_api._configure_context
    orig_api_verify = truststore_api._verify_peercerts_impl

    monkeypatch.setattr(
        truststore_api, "_configure_context", orig_openssl_configure
    )
    monkeypatch.setattr(
        truststore_api, "_verify_peercerts_impl", truststore_openssl._verify_peercerts_impl
    )
    monkeypatch.setattr(
        truststore_openssl, "_configure_context", orig_openssl_configure
    )

    defaults = types.SimpleNamespace(
        cafile=None,
        capath=str(capath),
        openssl_cafile_env="SSL_CERT_FILE",
        openssl_cafile=str(tmp_path / "cert.pem"),
        openssl_capath_env="SSL_CERT_DIR",
        openssl_capath=str(capath),
    )

    counters = {
        "get_default_verify_paths": 0,
        "listdir": 0,
    }

    def fake_get_default_verify_paths():
        counters["get_default_verify_paths"] += 1
        return defaults

    real_listdir = os.listdir

    def spy_listdir(path="."):
        if os.fspath(path) == str(capath):
            counters["listdir"] += 1
        return real_listdir(path)

    monkeypatch.setattr(
        truststore_openssl.ssl,
        "get_default_verify_paths",
        fake_get_default_verify_paths,
    )
    monkeypatch.setattr(truststore_openssl.os, "listdir", spy_listdir)

    yield capath, counters

    truststore.extract_from_ssl()
    truststore_openssl._configure_context = orig_openssl_configure
    truststore_api._configure_context = orig_api_configure
    truststore_api._verify_peercerts_impl = orig_api_verify


def _spy_set_default_verify_paths(ctx: truststore.SSLContext) -> list[int]:
    """Instrument the underlying CPython SSLContext.set_default_verify_paths."""
    calls: list[int] = []
    orig = ctx._ctx.set_default_verify_paths

    def spy() -> None:
        calls.append(1)
        orig()

    ctx._ctx.set_default_verify_paths = spy  # type: ignore[method-assign]
    return calls


def test_reused_ssl_context_configures_verify_paths_once(linux_truststore_env):
    """Repeated wrap_bio() on aiohttp's shared SSLContext must not repeat
    set_default_verify_paths() or rescan /usr/lib/ssl/certs."""
    from ssl_setup import inject_truststore

    _, counters = linux_truststore_env
    inject_truststore()

    ctx = aiohttp.connector._make_ssl_context(verified=True)
    assert isinstance(ctx, truststore.SSLContext)
    set_default_calls = _spy_set_default_verify_paths(ctx)

    for _ in range(50):
        ctx.wrap_bio(
            ssl.MemoryBIO(),
            ssl.MemoryBIO(),
            server_hostname="gql.twitch.tv",
        )

    assert len(set_default_calls) == 1
    assert counters["get_default_verify_paths"] == 1
    assert counters["listdir"] == 1


def test_reused_ssl_context_wrap_socket_configures_once(linux_truststore_env):
    """Repeated wrap_socket() calls on one context also configure verify paths once."""
    from ssl_setup import inject_truststore

    _, counters = linux_truststore_env
    inject_truststore()

    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    set_default_calls = _spy_set_default_verify_paths(ctx)

    for _ in range(10):
        s1, s2 = socket.socketpair()
        try:
            wrapped = ctx.wrap_socket(
                s1,
                do_handshake_on_connect=False,
                server_hostname="gql.twitch.tv",
            )
            wrapped.close()
        finally:
            s1.close()
            s2.close()

    assert len(set_default_calls) == 1
    assert counters["listdir"] == 1


def test_separate_contexts_each_configured_once_and_gc_collected(linux_truststore_env):
    """Per-context caching must configure each distinct SSLContext once and
    not prevent garbage collection via strong references."""
    from ssl_setup import inject_truststore

    _, counters = linux_truststore_env
    inject_truststore()

    ctx1 = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ctx2 = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    calls1 = _spy_set_default_verify_paths(ctx1)
    calls2 = _spy_set_default_verify_paths(ctx2)
    ref1 = weakref.ref(ctx1._ctx)

    for _ in range(5):
        ctx1.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="usher.ttvnw.net")
        ctx2.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="pubsub-edge.twitch.tv")

    assert len(calls1) == 1
    assert len(calls2) == 1
    assert counters["listdir"] == 2

    del ctx1, calls1
    gc.collect()
    assert ref1() is None


def test_fallback_cafile_loaded_once_per_context(monkeypatch, linux_truststore_env, tmp_path):
    """When OpenSSL's compiled-in cafile/capath are absent (cross-distro
    PyInstaller binary), fallback CA bundle loading runs once per context."""
    from ssl_setup import inject_truststore

    linux_truststore_env
    fallback_ca = tmp_path / "ca-bundle.crt"
    fallback_ca.write_text("", encoding="utf-8")

    monkeypatch.setattr(
        truststore_openssl.ssl,
        "get_default_verify_paths",
        lambda: types.SimpleNamespace(cafile=None, capath=None),
    )
    monkeypatch.setattr(
        truststore_openssl, "_CA_FILE_CANDIDATES", [str(fallback_ca)]
    )

    inject_truststore()
    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    loaded_cafiles: list[object] = []

    def fake_load_verify_locations(cafile=None, capath=None, cadata=None):
        loaded_cafiles.append(cafile)

    ctx._ctx.load_verify_locations = fake_load_verify_locations  # type: ignore[method-assign]

    for _ in range(10):
        ctx.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="www.twitch.tv")

    assert loaded_cafiles == [str(fallback_ca)]


def test_explicit_set_default_verify_paths_still_passes_through(linux_truststore_env):
    """Explicit caller invocations of set_default_verify_paths() remain direct."""
    from ssl_setup import inject_truststore

    linux_truststore_env
    inject_truststore()

    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    set_default_calls = _spy_set_default_verify_paths(ctx)

    ctx.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="gql.twitch.tv")
    ctx.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="gql.twitch.tv")
    assert len(set_default_calls) == 1

    ctx.set_default_verify_paths()
    assert len(set_default_calls) == 2


def test_failed_configuration_is_not_cached(monkeypatch, linux_truststore_env):
    """A transient failure during initial verification-path setup must be retried."""
    from ssl_setup import inject_truststore

    linux_truststore_env
    inject_truststore()

    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    attempts = 0
    orig = ctx._ctx.set_default_verify_paths

    def flaky_set_default():
        nonlocal attempts
        attempts += 1
        if attempts == 1:
            raise OSError("transient cert store error")
        orig()

    ctx._ctx.set_default_verify_paths = flaky_set_default  # type: ignore[method-assign]

    with pytest.raises(OSError, match="transient cert store error"):
        ctx.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="gql.twitch.tv")

    ctx.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="gql.twitch.tv")
    ctx.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="gql.twitch.tv")
    assert attempts == 2


def test_inject_truststore_is_idempotent(linux_truststore_env):
    """Calling inject_truststore() repeatedly must not stack wrappers."""
    from ssl_setup import inject_truststore

    linux_truststore_env
    inject_truststore()
    wrapped = truststore_api._configure_context

    inject_truststore()
    assert truststore_api._configure_context is wrapped

    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    set_default_calls = _spy_set_default_verify_paths(ctx)
    ctx.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="gql.twitch.tv")
    ctx.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="gql.twitch.tv")
    assert len(set_default_calls) == 1


def test_non_openssl_backend_is_untouched(monkeypatch):
    """macOS and Windows truststore backends must not be wrapped."""
    from ssl_setup import inject_truststore

    sentinel = object()
    monkeypatch.setattr(truststore_api, "_configure_context", sentinel)
    try:
        inject_truststore()
        assert truststore_api._configure_context is sentinel
    finally:
        truststore.extract_from_ssl()


def test_reentrant_configuration_does_not_deadlock(monkeypatch, linux_truststore_env):
    """A reentrant wrap_bio() triggered during initial setup must not deadlock."""
    from ssl_setup import inject_truststore

    linux_truststore_env
    inject_truststore()

    nested_done = False
    outer_ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    orig = outer_ctx._ctx.set_default_verify_paths

    def reentrant_set_default():
        nonlocal nested_done
        orig()
        if not nested_done:
            nested_done = True
            inner_ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
            inner_ctx.wrap_bio(
                ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="localhost"
            )

    outer_ctx._ctx.set_default_verify_paths = reentrant_set_default  # type: ignore[method-assign]
    outer_ctx.wrap_bio(ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="localhost")
    assert nested_done


def test_concurrent_wrap_bio_configures_once(linux_truststore_env):
    """Concurrent threads sharing one SSLContext must configure it exactly once."""
    from ssl_setup import inject_truststore

    linux_truststore_env
    inject_truststore()

    ctx = truststore.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    set_default_calls = _spy_set_default_verify_paths(ctx)
    barrier = threading.Barrier(8)

    def worker(_: int) -> None:
        barrier.wait(timeout=5)
        for _ in range(10):
            ctx.wrap_bio(
                ssl.MemoryBIO(), ssl.MemoryBIO(), server_hostname="gql.twitch.tv"
            )

    with ThreadPoolExecutor(max_workers=8) as pool:
        list(pool.map(worker, range(8)))

    assert len(set_default_calls) == 1


@pytest.mark.parametrize("entrypoint", ["main.py", "main_webui.py"])
def test_entrypoints_inject_truststore_before_twitch_import(entrypoint: str):
    """Both entry points must call inject_truststore() before importing twitch."""
    source = (PROJECT_ROOT / entrypoint).read_text(encoding="utf-8")
    tree = ast.parse(source)

    inject_line: int | None = None
    raw_inject_line: int | None = None
    twitch_import_line: int | None = None

    for node in ast.walk(tree):
        if isinstance(node, ast.Call):
            if isinstance(node.func, ast.Name) and node.func.id == "inject_truststore":
                inject_line = node.lineno
            elif (
                isinstance(node.func, ast.Attribute)
                and node.func.attr == "inject_into_ssl"
            ):
                raw_inject_line = node.lineno
        elif isinstance(node, ast.ImportFrom) and node.module == "twitch":
            twitch_import_line = node.lineno

    assert raw_inject_line is None, f"{entrypoint} still calls truststore.inject_into_ssl() directly"
    assert inject_line is not None, f"{entrypoint} does not call inject_truststore()"
    assert twitch_import_line is not None
    assert inject_line < twitch_import_line
