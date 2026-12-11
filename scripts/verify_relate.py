"""Run the real Relate engine; retain a fresh store and verification report."""
import json
from datetime import datetime, timezone
from pathlib import Path
from uuid import uuid4

import relate

ROOT = Path(__file__).resolve().parents[1]
OUT = ROOT / "outputs"
OUT.mkdir(exist_ok=True)
STORE = OUT / f"spike-{uuid4().hex[:8]}.rl"

DEPENDENTS = """
MATCH (n:Item)-[:DEPENDS_ON*1..99]->(s:Item {id: $id})
RETURN DISTINCT n.id AS id ORDER BY id
"""

with relate.connect(str(STORE)) as conn:
    conn.execute("""
    CREATE (s:Item {id:'limits', kind:'Source', content:'10000', revision:1}),
           (a:Item {id:'capacity', kind:'Assumption', content:'Pilot fits', revision:1}),
           (d:Item {id:'vendor', kind:'Decision', content:'Choose A', revision:1}),
           (t:Item {id:'integration', kind:'Task', content:'Integrate A', revision:1}),
           (u:Item {id:'branding', kind:'Task', content:'Design logo', revision:1}),
           (a)-[:DEPENDS_ON]->(s),
           (d)-[:DEPENDS_ON]->(a),
           (t)-[:DEPENDS_ON]->(d),
           (t)-[:DEPENDS_ON]->(a)
    """)
    affected = [r['id'] for r in conn.execute(DEPENDENTS, {'id': 'limits'}).fetchall()]
    assert affected == ['capacity', 'integration', 'vendor'], affected
    paths = conn.execute("""
        MATCH p=(n:Item {id:$target})-[:DEPENDS_ON*1..99]->(s:Item {id:$source})
        RETURN [x IN nodes(p) | x.id] AS chain
    """, {'target': 'integration', 'source': 'limits'}).fetchall()
    chains = [r['chain'] for r in paths]
    assert len(chains) == 2, chains

    conn.autocommit = False
    conn.execute("MATCH (s:Item {id:$id}) SET s.content=$value", {'id':'limits', 'value':'rollback'})
    conn.rollback()
    assert conn.execute("MATCH (s:Item {id:'limits'}) RETURN s.content AS value").single()['value'] == '10000'
    conn.rollback()
    conn.autocommit = True
    conn.execute("MATCH (s:Item {id:$id}) SET s.content=$value, s.revision=2", {'id':'limits', 'value':'1000'})

with relate.connect(str(STORE), read_only=True) as conn:
    row = conn.execute("MATCH (s:Item {id:'limits'}) RETURN s.content AS value, s.revision AS revision").single()
    assert row['value'] == '1000' and row['revision'] == 2, row
    assert conn.execute("MATCH (n:Item) RETURN count(n) AS total").single()['total'] == 5
    assert [r['id'] for r in conn.execute(DEPENDENTS, {'id':'limits'}).fetchall()] == affected

report = {
    'verified_at_utc': datetime.now(timezone.utc).isoformat(),
    'store': str(STORE.relative_to(ROOT)),
    'checks': ['real_engine', 'transitive_dependencies', 'deduplication',
               'independent_branch_excluded', 'explanation_paths',
               'parameter_binding', 'transaction_rollback', 'persistent_reopen'],
    'affected': affected,
    'explanation_paths': chains,
}
(OUT / 'relate-verification.json').write_text(json.dumps(report, indent=2), encoding='utf-8')
print(json.dumps(report, indent=2))
