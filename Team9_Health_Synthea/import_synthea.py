"""Load the pinned seven-file Synthea release into the prepared MySQL schema."""
import argparse
import configparser
import csv
import hashlib
import io
import json
from collections import defaultdict
from datetime import datetime, timezone
from pathlib import Path
from zipfile import ZipFile

import mysql.connector

ROOT = Path(__file__).resolve().parent
ARCHIVE = ROOT / 'source' / 'synthea.zip'
DIGEST = '2d96d9ea4dc099f433e648d6403a8651b5c5362c8d706ac8aeffb98ed33b5426'
COHORT = 'Synthea-88f05356'

def connect():
    parser = argparse.ArgumentParser()
    parser.add_argument('database')
    parser.add_argument('--defaults-file', required=True)
    args = parser.parse_args()
    config = configparser.ConfigParser(interpolation=None)
    with open(args.defaults_file, encoding='utf-8-sig') as fp:
        config.read_file(fp)
    c = config['client']
    return mysql.connector.connect(host=c['host'], port=c.getint('port'), user=c['user'],
                                   password=c['password'], database=args.database)

def instant(value):
    return datetime.fromisoformat(value).astimezone(timezone.utc).replace(tzinfo=None)

def read_source():
    if hashlib.sha256(ARCHIVE.read_bytes()).hexdigest() != DIGEST:
        raise ValueError('Source ZIP checksum mismatch')
    with ZipFile(ARCHIVE) as archive:
        data = {}
        for name in ('providers','patients','encounters','conditions','careplans','medications','procedures'):
            with archive.open(name + '.csv') as raw:
                data[name] = list(csv.DictReader(io.TextIOWrapper(raw, encoding='utf-8-sig')))
        return data

def load(db, data):
    cur = db.cursor()
    cur.execute("SELECT GET_LOCK(CONCAT('syn:',LEFT(SHA2(DATABASE(),256),50)),30)")
    if cur.fetchone()[0] != 1:
        raise RuntimeError('Another load is in progress')
    cur.execute("SELECT COUNT(*) FROM Clinician WHERE SyntheaRow IS NOT NULL")
    if cur.fetchone()[0]:
        raise RuntimeError('This archive has already been loaded. Use audit.py to verify it.')

    def insert(table, columns, rows):
        names = ['SyntheaRow', *columns.split()]
        sql = (f"INSERT INTO `{table}` (" + ','.join('`'+n+'`' for n in names)
               + ') VALUES (' + ','.join(['%s']*len(names)) + ')')
        batch = []
        for number, fields in enumerate(rows,1):
            if fields is None:
                continue
            batch.append((number,*fields))
            if len(batch) == 500:
                cur.executemany(sql,batch)
                batch.clear()
        if batch:
            cur.executemany(sql,batch)

    def ids(table, key, primary):
        cur.execute(f"SELECT `{key}`, `{primary}` FROM `{table}` WHERE SyntheaRow IS NOT NULL")
        return dict(cur.fetchall())

    if any(r['SPECIALITY'] != 'GENERAL PRACTICE' for r in data['providers']):
        raise ValueError('This release requires a new provider role mapping')
    insert('Clinician','SourceUUID Name Role Specialty',
           ((r['Id'],r['NAME'],'primary',r['SPECIALITY']) for r in data['providers']))
    providers = ids('Clinician','SourceUUID','ClinicianID')
    history = defaultdict(list)
    encounter = {r['Id']:r for r in data['encounters']}
    for r in data['encounters']:
        history[r['PATIENT']].append(r)

    def patients():
        for r in data['patients']:
            visits = history[r['Id']]
            groups = defaultdict(list)
            for v in visits:
                groups[v['PROVIDER']].append(v['START'])
            # Proxy for mandatory project field: most encounters, then UUID.
            doctor = min(groups,key=lambda k:(-len(groups[k]),k))
            yield (COHORT,r['Id'],r['FIRST']+' '+r['LAST'],r['GENDER'],r['BIRTHDATE'],
                   providers[doctor],min(groups[doctor])[:10])
    insert('User','SourceDataset SourceSubject Name Sex DOB PrimaryClinicianID PrimarySince',patients())
    users = ids('User','SourceSubject','UserID')
    insert('Visit','SourceUUID UserID ClinicianID StartsAt EndsAt Status',
           ((r['Id'],users[r['PATIENT']],providers[r['PROVIDER']],instant(r['START']),
             instant(r['STOP']),'completed') for r in data['encounters']))
    visits = ids('Visit','SourceUUID','VisitID')

    def related(name):
        for r in data[name]:
            v = encounter[r['ENCOUNTER']]
            if r['PATIENT'] != v['PATIENT']:
                raise ValueError('Source patient/encounter mismatch: '+r['ENCOUNTER'])
            yield r, users[r['PATIENT']], visits[r['ENCOUNTER']], providers[v['PROVIDER']]

    insert('UserHistory','UserID VisitID Category Event Detail Status OnsetDate EndDate',
           ((u,v,'condition',r['DESCRIPTION'],r['SYSTEM']+' '+r['CODE'],
             'ended' if r['STOP'] else 'open',r['START'],r['STOP'] or None)
            for r,u,v,_ in related('conditions')))
    insert('TreatmentPlan','SourceUUID UserID VisitID AssignedByClinicianID Name Description StartDate EndDate Status',
           ((r['Id'],u,v,p,r['DESCRIPTION'],r['REASONDESCRIPTION'] or None,r['START'],
             r['STOP'] or None,'ended' if r['STOP'] else 'open') for r,u,v,p in related('careplans')))
    def medications():
        for n, (r,u,v,p) in enumerate(related('medications'),1):
            if r['STOP'] and r['STOP'][:10] < r['START'][:10]:
                cur.execute("INSERT INTO ImportException VALUES (%s,%s,%s,%s)",
                            ('medications.csv',n,'STOP precedes START',json.dumps(r)))
                yield None
            else:
                yield u,v,p,'primary',r['DESCRIPTION'],r['START'][:10],r['STOP'][:10] or None
    insert('Prescription','UserID VisitID ClinicianID AuthorRole DrugName StartDate EndDate',medications())
    insert('Procedure','UserID VisitID ClinicianID Name Code PerformedAt',
           ((u,v,p,r['DESCRIPTION'],r['CODE'],instant(r['START'])) for r,u,v,p in related('procedures')))
    db.commit()

if __name__ == '__main__':
    source = read_source()
    with connect() as connection:
        load(connection,source)
    print('Committed',sum(map(len,source.values())),'CSV records from',len(source),'files.')
