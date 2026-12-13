"""Small anonymous host for Python Spider callbacks in the script guest."""
import requests
from lxml import etree


class Spider:
    def __init__(self, *args, **kwargs):
        self.session = requests.Session()

    def fetch(self, url, **opts):
        opts.setdefault("timeout", 7)
        return requests.get(url, **opts)

    def post(self, url, **opts):
        opts.setdefault("timeout", 7)
        return requests.post(url, **opts)

    def html(self, text):
        return etree.HTML(text)

    def log(self, *args):
        pass

    def getProxyUrl(self, *args):
        return "http://127.0.0.1/"
