import unittest
from app.org_chart_graph import extract_chart
from app.relationship_answers import name_matches


class OrgChartGraphTests(unittest.TestCase):
    def fixture(self,connect=True):
        boxes=[(0,0,100,30),(0,100,100,130),(150,100,250,130)]
        drawings=[{'type':'f','rect':box,'items':[]} for box in boxes]
        if connect:
            for a,b in [((50,30),(50,60)),((50,60),(200,60)),((50,60),(50,94)),((200,60),(200,94))]:
                drawings.append({'type':'s','items':[('l',a,b)]})
            for x in (50,200):
                a,b,c=(x,100),(x-3,93),(x+3,93)
                drawings.append({'type':'f','rect':(x-3,93,x+3,100),'items':[('l',a,b),('l',b,c),('l',c,a)]})
        blocks=[{'bbox':(3,3,97,27),'text':'Director\nDr. Mara V. Hayes — Ph.D.'},
                {'bbox':(3,103,97,127),'text':'Research Lead\nDr. Lina Park — Ph.D.'},
                {'bbox':(153,103,247,127),'text':'Operations Lead\nDr. Alex Reed — M.B.A.'}]
        return drawings,blocks

    def test_actual_connectors_not_position_establish_edges(self):
        graph=extract_chart(*self.fixture())
        self.assertTrue(graph['complete']);self.assertEqual(len(graph['edges']),2)
        ids={node['id']:node['name'] for node in graph['nodes']}
        self.assertEqual({(ids[e['parent']],ids[e['child']]) for e in graph['edges']},
                         {('Dr. Mara V. Hayes','Dr. Lina Park'),('Dr. Mara V. Hayes','Dr. Alex Reed')})
        self.assertEqual(extract_chart(*self.fixture(False))['edges'],[])

    def test_broken_connector_does_not_create_relationship(self):
        drawings,blocks=self.fixture();drawings.pop(3)
        graph=extract_chart(drawings,blocks)
        self.assertEqual(graph['edges'],[]);self.assertFalse(graph['complete'])

    def test_source_name_matching_handles_honorifics_and_fused_initials(self):
        self.assertTrue(name_matches('Doctor Mara V. Hayes','Dr. Mara V. Hayes'))
        self.assertTrue(name_matches('Doctor Maravi Hayes','Dr. Mara V. Hayes'))
        self.assertFalse(name_matches('Doctor Mira Hayes','Dr. Mara V. Hayes'))
