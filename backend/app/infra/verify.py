import socket
import ssl
import time

from cryptography import x509

from .http import Deadline


def served_leaf(host, port, server_name, timeout, connect_host=None):
    ctx = ssl.create_default_context()
    ctx.check_hostname = False
    ctx.verify_mode = ssl.CERT_NONE
    # `timeout` applies to each socket operation; a peer that trickles the handshake would restart it every time, so the whole
    # connect + handshake also gets a wall-clock deadline (a watchdog shuts the socket down).
    with Deadline(max(1.0, 2.0 * float(timeout))) as dl:
        try:
            with socket.create_connection((connect_host or host, port), timeout=timeout) as sock:
                dl.register(sock)
                with ctx.wrap_socket(sock, server_hostname=server_name or host) as tls:
                    dl.register(tls)
                    der = tls.getpeercert(binary_form=True)
        except OSError as e:
            if dl.fired.is_set():
                raise TimeoutError(f"TLS handshake did not finish within {2 * timeout:g} s (hard deadline)") from e
            raise
    return x509.load_der_x509_certificate(der)


def handshake_matches(endpoint, expected_serial_int, timeout, retries, delay, connect_host=None, fetch=served_leaf, sleep=time.sleep):
    last = "no attempt"
    for attempt in range(1, retries + 1):
        try:
            leaf = fetch(endpoint["host"], endpoint["port"], endpoint.get("server_name"), timeout, connect_host)
            if leaf.serial_number == expected_serial_int:
                return True, "serial matched"
            last = f"served serial {leaf.serial_number:X} differs from expected"
        except Exception as e:
            last = f"handshake failed: {e}"
        if attempt < retries:
            sleep(delay * attempt)
    return False, last
