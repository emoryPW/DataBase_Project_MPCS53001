import json
from collections import defaultdict
from pathlib import Path
from import_synthea import connect, read_source

ROOT = Path(__file__).resolve().parent
TARGET = dict(providers='Clinician',patients='User',encounters='Visit',conditions='UserHistory',
              careplans='TreatmentPlan',medications='Prescription',procedures='Procedure')

def audit(db):
    cur = db.cursor()
    def rows(sql, params=()):
        cur.execute(sql,params)
        return cur.fetchall()

    tables = rows("SELECT TABLE_NAME,TABLE_TYPE FROM information_schema.TABLES WHERE TABLE_SCHEMA=DATABASE() ORDER BY TABLE_NAME")
    counts = {name:rows(f"SELECT COUNT(*) FROM `{name}`")[0][0] for name,_ in tables}
    source = read_source()
    coverage = {}
    for key,table in TARGET.items():
        imported = {x for x, in rows(f"SELECT SyntheaRow FROM `{table}` WHERE SyntheaRow IS NOT NULL")}
        rejected = {n for n, in rows("SELECT SourceRow FROM ImportException WHERE SourceFile=%s",(key+'.csv',))}
        assert not imported.intersection(rejected) and imported|rejected == set(range(1,len(source[key])+1)), key
        coverage[key] = dict(source=len(source[key]),imported=len(imported),excluded=sorted(rejected))
    keys = defaultdict(list)
    for table,name,col,parent,target in rows("""
        SELECT TABLE_NAME, CONSTRAINT_NAME, COLUMN_NAME, REFERENCED_TABLE_NAME, REFERENCED_COLUMN_NAME
        FROM information_schema.KEY_COLUMN_USAGE WHERE TABLE_SCHEMA=DATABASE()
        AND REFERENCED_TABLE_NAME IS NOT NULL ORDER BY TABLE_NAME,CONSTRAINT_NAME,ORDINAL_POSITION"""):
        keys[(table,name,parent)].append((col,target))
    orphans = {}
    for (table,name,parent),cols in keys.items():
        match = ' AND '.join(f"p.`{b}`=c.`{a}`" for a,b in cols)
        present = ' AND '.join(f"c.`{a}` IS NOT NULL" for a,_ in cols)
        n = rows(f"SELECT COUNT(*) FROM `{table}` c WHERE {present} AND NOT EXISTS (SELECT 1 FROM `{parent}` p WHERE {match})")[0][0]
        orphans[f'{table}.{name} -> {parent}'] = n
        assert n == 0, name
    results = []
    for stmt in (ROOT/'06_queries.sql').read_text().split(';'):
        if stmt.strip():
            data = rows(stmt)
            results.append(dict(query=stmt.strip().splitlines()[0],columns=cur.column_names,rows=data))
    report = dict(database=db.database, mysql=rows("SELECT VERSION()")[0][0],
                  base_tables=[n for n,t in tables if t=='BASE TABLE'],counts=counts,
                  csv=coverage,foreign_keys=orphans,queries=results)
    (ROOT/'audit.json').write_text(json.dumps(report,indent=2,default=str,ensure_ascii=False),encoding='utf-8')

if __name__=='__main__':
    with connect() as db:
        audit(db)
