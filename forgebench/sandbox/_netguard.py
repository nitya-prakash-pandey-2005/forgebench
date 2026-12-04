"""ForgeBench sandbox network guard (best effort, Python processes only).

The sandbox runners copy this file into a private directory as
``sitecustomize.py`` and put that directory first on ``PYTHONPATH``. Python
imports ``sitecustomize`` at start-up, so every Python process started inside
the sandbox (the test run and any subprocess it spawns) gets:

* ``socket.socket.connect`` / ``connect_ex`` / ``sendto`` refusing non-loopback
  INET/INET6 addresses (``OSError`` with a clear "network access is disabled" message);
* ``socket.getaddrinfo`` / ``gethostbyname`` / ``gethostbyname_ex`` refusing to
  resolve anything but loopback names, so DNS never leaves the machine.

Loopback (127.0.0.0/8, ::1, localhost) and AF_UNIX stay allowed: Windows
``socket.socketpair()`` and asyncio need them.

It only activates when ``FORGEBENCH_NETWORK=blocked`` is set (the runners set it),
so the file is inert anywhere else. It is NOT a security boundary (``python -S``,
``-I``, ctypes or native code bypass it); ``DockerRunner`` uses ``--network none``
for real isolation.
"""
import os

BLOCK_MESSAGE = "ForgeBench sandbox: network access is disabled"


def _install():  # noqa: C901 - one self-contained function keeps the file importable as sitecustomize
    import socket

    if getattr(socket, "_forgebench_netguard", False):
        return
    allowed_names = {"localhost", "localhost.localdomain", "ip6-localhost", "ip6-loopback", ""}

    def is_local(host):
        if host is None:
            return True
        if isinstance(host, bytes):
            host = host.decode("ascii", "ignore")
        h = str(host).strip().strip("[]").lower()
        if h in allowed_names or h == "::1" or h == "0:0:0:0:0:0:0:1" or h == "0.0.0.0" or h == "::":
            return True
        return h.startswith("127.") or h.startswith("::ffff:127.")

    def refuse(target):
        err = OSError("%s (attempted to reach %r)" % (BLOCK_MESSAGE, target))
        err.errno = 111  # ECONNREFUSED-like, so callers treat it as a connection failure
        return err

    inet = {getattr(socket, "AF_INET", None), getattr(socket, "AF_INET6", None)}
    sock_cls = socket.socket
    orig_connect, orig_connect_ex, orig_sendto = sock_cls.connect, sock_cls.connect_ex, sock_cls.sendto

    def _check(sock, address):
        if sock.family in inet and isinstance(address, tuple) and address and not is_local(address[0]):
            raise refuse(address[0])

    def connect(self, address):
        _check(self, address)
        return orig_connect(self, address)

    def connect_ex(self, address):
        _check(self, address)
        return orig_connect_ex(self, address)

    def sendto(self, data, *args):
        address = args[-1] if args else None
        _check(self, address)
        return orig_sendto(self, data, *args)

    sock_cls.connect, sock_cls.connect_ex, sock_cls.sendto = connect, connect_ex, sendto

    orig_getaddrinfo = socket.getaddrinfo
    orig_gethostbyname = socket.gethostbyname
    orig_gethostbyname_ex = socket.gethostbyname_ex

    def gai_refuse(host):
        return socket.gaierror(getattr(socket, "EAI_NONAME", -2),
                               "%s (DNS lookup of %r refused)" % (BLOCK_MESSAGE, host))

    def is_ip_literal(host):
        try:
            import ipaddress
            ipaddress.ip_address((host.decode("ascii", "ignore") if isinstance(host, bytes) else str(host)).strip("[]"))
            return True
        except ValueError:
            return False

    def getaddrinfo(host, *args, **kwargs):
        # numeric addresses need no DNS; the connect() guard refuses them if non-local
        if not is_local(host) and not is_ip_literal(host):
            raise gai_refuse(host)
        return orig_getaddrinfo(host, *args, **kwargs)

    def gethostbyname(host):
        if not is_local(host):
            raise gai_refuse(host)
        return orig_gethostbyname(host)

    def gethostbyname_ex(host):
        if not is_local(host):
            raise gai_refuse(host)
        return orig_gethostbyname_ex(host)

    socket.getaddrinfo, socket.gethostbyname, socket.gethostbyname_ex = getaddrinfo, gethostbyname, gethostbyname_ex
    socket._forgebench_netguard = True


if os.environ.get("FORGEBENCH_NETWORK", "") == "blocked":
    try:
        _install()
    except Exception:  # never break interpreter start-up
        pass
