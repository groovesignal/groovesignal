"""Reading what another service or device answers: only so much, and only for so long. One that sends without end, or a byte now
and then, would otherwise fill the memory or hold up whoever waits for it."""
import time
import urllib.request


def read(response, most, seconds=30):
    """The whole answer. An OSError when it is longer than `most` bytes, takes longer, or ends early."""
    pieces, size, end = [], 0, time.monotonic() + seconds
    while piece := response.read1(65536):
        pieces.append(piece)
        size += len(piece)
        if size > most:
            raise OSError("the answer is too long")
        if time.monotonic() > end:
            raise OSError("the answer takes too long")
    if getattr(response, "length", None):  # read1() does not say that some is missing
        raise OSError("the answer was cut short")
    return b"".join(pieces)


class OnlyHttps(urllib.request.HTTPRedirectHandler):
    """A cover's address comes from outside. It must not lead to a device at home, and those rarely have a certificate."""
    def redirect_request(self, request, file, code, message, headers, address):
        file.close()  # or all of what comes with it is read
        return super().redirect_request(request, file, code, message, headers, address) if address.startswith("https://") else None


covers = urllib.request.build_opener(OnlyHttps).open
