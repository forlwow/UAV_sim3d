"""仅允许明确的本机、私网和共享地址，忽略转发头。"""
from ipaddress import ip_address, ip_network
from http.server import HTTPServer, ThreadingHTTPServer

ALLOWED = tuple(map(ip_network, ('127.0.0.0/8', '10.0.0.0/8', '172.16.0.0/12',
                                 '192.168.0.0/16', '100.64.0.0/10')))


def allowed(source):
    return any(ip_address(source) in net for net in ALLOWED)


class Restricted:
    def verify_request(self, request, client_address):
        request.settimeout(12)
        return allowed(client_address[0])


class LocalHTTP(Restricted, HTTPServer):
    pass


class StudioHTTP(Restricted, ThreadingHTTPServer):
    pass
