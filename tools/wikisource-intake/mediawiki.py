"""MediaWiki response validation and rate-limited transport."""

import hashlib
import http.client
import json
import threading
import time
import unicodedata
from urllib.parse import urlencode


class Rejected(ValueError):
    pass


def require(condition, reason):
    if not condition:
        raise Rejected(reason)


def sha256(data):
    return hashlib.sha256(data).hexdigest()


def validate_chars(text, allowed="\n"):
    require(all(c not in "\ufffd\ufeff" and
                (c in allowed or unicodedata.category(c) not in {"Cc", "Cs"})
                for c in text), "invalid_character")


def decode_json(data):
    def unique(pairs):
        result = {}
        for key, value in pairs:
            require(key not in result, "duplicate_json_key")
            result[key] = value
        return result

    text = data.decode("utf-8", errors="strict")
    validate_chars(text, "\n\t")
    return json.loads(text, object_pairs_hook=unique)


def load_json(path):
    return decode_json(path.read_bytes())


class MediaWiki:
    """One shared request slot and cooldown across languages and clients."""

    _lock = threading.Lock()
    _last_read = None
    _stopped = None
    languages = frozenset({"fr", "de", "ru"})

    def __init__(self, user_agent, *, connect=http.client.HTTPSConnection,
                 clock=time.monotonic, sleep=time.sleep, record=None):
        require(isinstance(user_agent, str) and user_agent.strip(), "missing_user_agent")
        validate_chars(user_agent, "")
        self.user_agent = user_agent
        self.connect = connect
        self.clock = clock
        self.sleep = sleep
        self.events = []
        self.record = record if record is not None else self.events.append

    def get(self, language, parameters):
        require(language in self.languages, "unsupported_language")
        with MediaWiki._lock:
            require(MediaWiki._stopped is None, f"mediawiki_stopped:{MediaWiki._stopped}")
            if MediaWiki._last_read is not None:
                remaining = 5 - (self.clock() - MediaWiki._last_read)
                while remaining > 0:
                    self.sleep(remaining)
                    remaining = 5 - (self.clock() - MediaWiki._last_read)
            connection = self.connect(f"{language}.wikisource.org", timeout=30)
            try:
                connection.request("GET", "/w/api.php?" + urlencode(parameters),
                                   headers={"User-Agent": self.user_agent})
                response = connection.getresponse()
                status = response.status
                if status in {429, 503}:
                    retry_after = response.getheader("Retry-After")
                    MediaWiki._stopped = status
                    self.record({"language": language, "status": status, "retry_after": retry_after})
                    raise Rejected(f"mediawiki_http:{status}")
                require(status == 200, f"mediawiki_http:{status}")
                data = response.read()
            finally:
                MediaWiki._last_read = self.clock()
                connection.close()
        return decode_json(data)
