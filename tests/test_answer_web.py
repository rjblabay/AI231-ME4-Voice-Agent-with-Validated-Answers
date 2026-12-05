from types import SimpleNamespace
from unittest.mock import patch
import unittest
from urllib.parse import urlparse
from app.research_sources import fetch_source,UnsafeSource


class WebBoundaryTests(unittest.TestCase):
    def setup_connections(self,responses):
        self.connections=[]
        def connect(host,timeout):
            self.connections.append(host)
            return SimpleNamespace(request=lambda *a,**k:None,getresponse=lambda:responses.pop(0),close=lambda:None)
        return patch('app.research_sources.http.client.HTTPSConnection',side_effect=connect)

    @staticmethod
    def response(status,location=None):
        headers={'Location':location,'Content-Type':'text/html'}
        chunks=[b'<html><body>Verified public text.</body></html>',b'']
        return SimpleNamespace(status=status,getheader=lambda key,default=None:headers.get(key,default),
                               read1=lambda size:chunks.pop(0))

    def addresses(self,host,port,**kwargs):
        return [(2,1,6,'',('127.0.0.1' if host=='private.test' else '93.184.216.34',443))]

    def test_bounded_public_redirect_preserves_final_citation_url(self):
        with patch('app.research_sources.socket.getaddrinfo',side_effect=self.addresses),self.setup_connections([
            self.response(302,'https://final.test/page'),self.response(200)]):
            page=fetch_source('https://first.test/start',redirects=2)
        self.assertEqual(page['resolved_url'],'https://final.test/page')
        self.assertEqual(self.connections,['first.test','final.test'])
        self.assertIn('Verified public text',page['text'])

    def test_private_redirect_never_connects_to_private_target(self):
        with patch('app.research_sources.socket.getaddrinfo',side_effect=self.addresses),self.setup_connections([
            self.response(302,'https://private.test/secret')]):
            with self.assertRaises(UnsafeSource):fetch_source('https://first.test',redirects=2)
        self.assertEqual(self.connections,['first.test'])

    def test_redirect_loop_stops_and_legacy_default_does_not_follow(self):
        with patch('app.research_sources.socket.getaddrinfo',side_effect=self.addresses),self.setup_connections([
            self.response(302,'/again') for _ in range(3)]):
            with self.assertRaises(ValueError):fetch_source('https://first.test',redirects=2)
        self.assertEqual(len(self.connections),3)
        with patch('app.research_sources.socket.getaddrinfo',side_effect=self.addresses),self.setup_connections([self.response(302,'/again')]):
            with self.assertRaises(ValueError):fetch_source('https://first.test')
        self.assertEqual(len(self.connections),1)


if __name__=='__main__':unittest.main()
