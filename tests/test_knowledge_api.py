from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from fastapi.testclient import TestClient
from app.dashboard.server import app
from app.collections import Collections
from app.document_pipeline import Documents


class KnowledgeAPITests(unittest.TestCase):
    def test_grounded_answer_and_calculation_api(self):
        with tempfile.TemporaryDirectory() as temporary:
            root=Path(temporary);docs=Documents(root/'documents');cid='a'*32
            docs.register(cid,'f','values.csv','b'*64,'csv')
            docs.save(cid,'f',1,{'locator':{'source_path':'values.csv','table':1},'segments':[
                {'kind':'table_row','row':1,'cells':['name','amount'],'line_start':1,'line_end':1},
                {'kind':'table_row','row':2,'cells':['alpha','2.5'],'line_start':2,'line_end':2},
                {'kind':'table_row','row':3,'cells':['beta','3.5'],'line_start':3,'line_end':3}], 'assets':[],'gaps':[]})
            docs.finish(cid,'f',1,{})
            store=Collections(root/'collections',docs);store.sync(cid)
            with patch('app.dashboard.knowledge_routes.Collections',return_value=store):
                client=TestClient(app,base_url='http://127.0.0.1:8780');headers={'x-me3-dashboard':'1'}
                self.assertEqual(client.get('/api/collections').status_code,200)
                self.assertEqual(client.get('/api/collections/'+cid).json()['indexed_units'],1)
                self.assertEqual(client.post('/api/knowledge/ask',json={'question':'alpha','collection_id':cid}).status_code,403)
                answer=client.post('/api/knowledge/ask',headers=headers,json={'question':'alpha','collection_id':cid}).json()
                self.assertEqual(answer['status'],'supported')
                result=client.post('/api/knowledge/calculate',headers=headers,json={'collection_id':cid,'table_id':'f:csv','operation':'sum','column':'amount'}).json()
                self.assertEqual(result['result'],'6.0');self.assertEqual(result['rows_used'],2)
                self.assertEqual(client.post('/api/knowledge/calculate',headers=headers,json={'collection_id':cid,'table_id':'f:csv','operation':'execute SQL'}).status_code,422)


if __name__=='__main__':unittest.main()
