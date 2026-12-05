import unittest
from app.dependency_graph import traverse


class DependencyTests(unittest.TestCase):
    def test_transitive_closure_order_and_concurrent_layers(self):
        rows=[{'Code':'C 401','Prerequisites':'C 301'}, {'Code':'C 301','Prerequisites':'C 201, M 101'},
              {'Code':'C 201','Prerequisites':'C 101'},{'Code':'C 101','Prerequisites':'None'},
              {'Code':'M 101','Prerequisites':'None'}]
        r=traverse(rows,'C401','Code','Prerequisites')
        self.assertEqual(r['layers'][0],['C 101','M 101'])
        self.assertEqual(r['order'][-1],'C 401');self.assertFalse(r['partial'])
        self.assertIn(['C 201','M 101'],r['concurrent_pairs'])
        self.assertNotIn(['C 101','C 201'],r['concurrent_pairs'])
    def test_missing_nodes_conflicts_cycles_and_alternatives_are_not_silent(self):
        with self.assertRaises(ValueError):traverse([{'Code':'A 101','Deps':'B 101'},{'Code':'B 101','Deps':'A 101'}],'A101','Code','Deps')
        r=traverse([{'Code':'A 101','Deps':'B 101 or C 101'}],'A101','Code','Deps')
        self.assertTrue(r['partial'])
        with self.assertRaises(ValueError):traverse([{'Code':'A 101','Deps':'None'},{'Code':'A 101','Deps':'B 101'}],'A101','Code','Deps')
