from app.shared.text_utils import extract_client_ip


def test_spoofed_left_hops_are_ignored() -> None:
    assert extract_client_ip({"x-forwarded-for": "6.6.6.6, 10.0.0.5"}, "127.0.0.1") == "10.0.0.5"


def test_falls_back_to_socket_host() -> None:
    assert extract_client_ip({}, "127.0.0.1") == "127.0.0.1"
