import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from app.collections import Collections
from app.document_pipeline import Documents
from app.answer_service import AnswerService


class WebFallbackTests(unittest.TestCase):
    def test_blocked_page_can_use_identified_search_excerpt_with_exact_quotes(self):
        with tempfile.TemporaryDirectory() as tmp:
            store=Collections(Path(tmp)/'collections',Documents(Path(tmp)/'documents'))
            snippet='Batman is the superhero identity of Bruce Wayne, a wealthy Gotham City philanthropist.'
            def model(stage,payload,timeout):
                if stage=='verify':return {'relevant':True,'claims':[True],'conflicts':[]}
                evidence=payload['evidence'][0]
                return {'claims':[{'text':'Batman is the superhero identity of Bruce Wayne.',
                    'supports':[{'evidence_id':evidence['id'],'quote':'Batman is the superhero identity of Bruce Wayne'}]}]}
            service=AnswerService(store,model,web_search=lambda query:[{'title':'Batman','url':'https://www.dc.com/characters/batman','content':snippet}])
            with patch('app.research_sources.public_addresses'),patch('app.research_sources.fetch_source',side_effect=ValueError('HTTP 403')):
                result=service.answer('Who is Batman?',session_id='web',scope='auto')
            self.assertEqual(result['status'],'supported',result)
            self.assertEqual(result['citations'][0]['locator']['evidence_kind'],'search_excerpt')
            self.assertIn('search excerpt',result['speech'])
            self.assertTrue(service.verify_claims(result['citations'])['valid'])

    def test_private_url_search_excerpt_is_not_accepted(self):
        from app.research_sources import UnsafeSource
        with tempfile.TemporaryDirectory() as tmp:
            store=Collections(Path(tmp)/'collections',Documents(Path(tmp)/'documents'))
            service=AnswerService(store,web_search=lambda query:[{'url':'https://localhost/secret','content':'Secret facts'}])
            with patch('app.research_sources.public_addresses',side_effect=UnsafeSource('private')):
                self.assertEqual(service.web_evidence('facts'),[])


if __name__=='__main__':unittest.main()
