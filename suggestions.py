"""Private-by-default agent tickets. SQLite only, no external services."""
import json
import os
import secrets
import sqlite3
from contextlib import contextmanager

STATUSES = ('new', 'reviewing', 'needs_info', 'planned', 'in_progress', 'done', 'declined')
ROLES = ('agent', 'coordinator', 'admin')

class Denied(ValueError):
    pass

class Missing(ValueError):
    pass

class Conflict(ValueError):
    pass


def text(value, maximum, name):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > maximum:
        raise ValueError(f'{name} must contain 1–{maximum} characters')
    return value.strip()


class Board:
    def __init__(self, path):
        self.path = path

    @contextmanager
    def db(self):
        os.makedirs(os.path.dirname(os.path.abspath(self.path)), exist_ok=True)
        db = sqlite3.connect(self.path, timeout=10)
        db.row_factory = sqlite3.Row
        db.execute('PRAGMA foreign_keys=ON')
        db.execute('PRAGMA max_page_count=32768')
        db.executescript('''
        CREATE TABLE IF NOT EXISTS board_roles(actor TEXT PRIMARY KEY, role TEXT NOT NULL, label TEXT NOT NULL);
        CREATE TABLE IF NOT EXISTS board_tickets(
          id TEXT PRIMARY KEY, actor TEXT NOT NULL, label TEXT NOT NULL,
          title TEXT NOT NULL, details TEXT NOT NULL, kind TEXT NOT NULL,
          status TEXT NOT NULL DEFAULT 'new', flagged INTEGER NOT NULL DEFAULT 0,
          flag_reason TEXT NOT NULL DEFAULT '', assignee TEXT NOT NULL DEFAULT '',
          version INTEGER NOT NULL DEFAULT 1, created TEXT DEFAULT CURRENT_TIMESTAMP,
          updated TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE INDEX IF NOT EXISTS board_owner ON board_tickets(actor,updated);
        CREATE TABLE IF NOT EXISTS board_messages(
          id INTEGER PRIMARY KEY, ticket TEXT REFERENCES board_tickets(id), actor TEXT NOT NULL,
          label TEXT NOT NULL, role TEXT NOT NULL, body TEXT NOT NULL, event TEXT NOT NULL DEFAULT 'reply',
          created TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE INDEX IF NOT EXISTS board_thread ON board_messages(ticket,id);
        ''')
        try:
            with db:
                yield db
        finally:
            db.close()

    def identity(self, db, actor):
        if not actor:
            raise Denied('An authenticated credential is required')
        if actor == 'owner':
            return {'actor':actor, 'role':'owner', 'label':'Owner'}
        row = db.execute('SELECT role,label FROM board_roles WHERE actor=?', (actor,)).fetchone()
        return {'actor':actor, 'role':row['role'] if row else 'agent',
                'label':row['label'] if row else 'Agent '+actor[-8:]}

    def ticket(self, db, who, key):
        row = db.execute('SELECT * FROM board_tickets WHERE id=?',(key,)).fetchone()
        if row is None or (who['role']=='agent' and row['actor']!=who['actor']):
            raise Missing('Ticket not found')
        return dict(row)

    def run(self, actor, action, args):
        with self.db() as db:
            db.execute('BEGIN IMMEDIATE')
            who = self.identity(db, actor)
            manager = who['role'] != 'agent'
            if action=='identity':
                return who
            if action=='roles':
                if who['role'] not in ('owner','admin'):
                    raise Denied('Admin permission required')
                return {'roles':[dict(r) for r in db.execute('SELECT * FROM board_roles ORDER BY label')]}
            if action=='set_role':
                if who['role'] not in ('owner','admin'):
                    raise Denied('Admin permission required')
                target = text(args.get('actor'),80,'Credential ID')
                role = args.get('role')
                if target=='owner' or role not in ROLES:
                    raise ValueError('Choose agent, coordinator or admin for an agent credential')
                existing = self.identity(db,target)
                if who['role']!='owner' and (role=='admin' or existing['role']=='admin'):
                    raise Denied('Only the owner can grant or remove admin permissions')
                label = text(args.get('label'),80,'Agent name')
                db.execute('INSERT INTO board_roles VALUES(?,?,?) ON CONFLICT(actor) DO UPDATE SET role=excluded.role,label=excluded.label', (target,role,label))
                return {'ok':True}
            if action=='create':
                title = text(args.get('title'),160,'Title')
                details = text(args.get('details'),8000,'Details')
                kind = args.get('kind','feature')
                if kind not in ('feature','package','bug'):
                    raise ValueError('Choose feature, package or bug')
                if db.execute('SELECT count(*) FROM board_tickets WHERE actor=?',(actor,)).fetchone()[0]>=500:
                    raise ValueError('Ticket limit reached for this credential')
                key='S-'+secrets.token_hex(5).upper()
                db.execute('INSERT INTO board_tickets(id,actor,label,title,details,kind) VALUES(?,?,?,?,?,?)', (key,actor,who['label'],title,details,kind))
                return self.ticket(db,who,key)
            if action=='list':
                clauses, values = ([],[]) if manager else (['actor=?'],[actor])
                for field in ('status','kind'):
                    if args.get(field):
                        clauses.append(field+'=?'); values.append(args[field])
                if args.get('flagged'):
                    clauses.append('flagged=1')
                if args.get('q'):
                    clauses.append('(instr(lower(title),?)>0 OR instr(lower(details),?)>0)')
                    values.extend([str(args['q']).lower()]*2)
                where = ' WHERE '+' AND '.join(clauses) if clauses else ''
                offset=args.get('offset',0)
                if type(offset)!=int or offset<0:
                    raise ValueError('Offset must be a non-negative integer')
                total=db.execute('SELECT count(*) FROM board_tickets'+where,values).fetchone()[0]
                rows=db.execute('SELECT *, (SELECT count(*) FROM board_messages WHERE ticket=board_tickets.id AND event=\'reply\') AS replies FROM board_tickets'+where+' ORDER BY updated DESC,rowid DESC LIMIT 50 OFFSET ?', values+[offset])
                stats = db.execute('SELECT status, count(*) AS n FROM board_tickets'+(' WHERE actor=?' if not manager else '')+' GROUP BY status', () if manager else (actor,))
                return {'tickets':[dict(r) for r in rows], 'total':total, 'nextOffset':offset+50 if total>offset+50 else None, 'counts':{r['status']:r['n'] for r in stats}, 'identity':who}
            ticket=self.ticket(db,who,text(args.get('id'),40,'Ticket ID'))
            if action=='get':
                ticket['messages']=[dict(r) for r in db.execute('SELECT * FROM board_messages WHERE ticket=? ORDER BY id',(ticket['id'],))]
                return ticket
            if action=='reply':
                body=text(args.get('body'),8000,'Reply')
                if db.execute('SELECT count(*) FROM board_messages WHERE ticket=?',(ticket['id'],)).fetchone()[0]>=1000:
                    raise ValueError('Reply limit reached')
                db.execute('INSERT INTO board_messages(ticket,actor,label,role,body) VALUES(?,?,?,?,?)',(ticket['id'],actor,who['label'],who['role'],body))
                db.execute('UPDATE board_tickets SET updated=CURRENT_TIMESTAMP,version=version+1 WHERE id=?',(ticket['id'],))
            elif action=='update':
                if not manager:
                    raise Denied('Coordinator permission required')
                if type(args.get('version')) != int or args.get('version') != ticket['version']:
                    raise Conflict('This ticket changed. Refresh it before saving.')
                patch={}
                if 'status' in args:
                    if args['status'] not in STATUSES:
                        raise ValueError('Unknown status')
                    patch['status']=args['status']
                if 'flagged' in args:
                    if type(args['flagged'])!=bool:
                        raise ValueError('Flagged must be boolean')
                    patch['flagged']=int(args['flagged'])
                    patch['flag_reason']=text(args.get('flag_reason'),1000,'Flag reason') if args['flagged'] else ''
                if 'assignee' in args:
                    value=args['assignee']
                    if not isinstance(value,str) or len(value)>80:
                        raise ValueError('Assignee must be at most 80 characters')
                    patch['assignee']=value.strip()
                if not patch:
                    raise ValueError('No changes supplied')
                db.execute('UPDATE board_tickets SET '+','.join(k+'=?' for k in patch)+',updated=CURRENT_TIMESTAMP,version=version+1 WHERE id=?',list(patch.values())+[ticket['id']])
                changes=', '.join(f'{k} → {v}' for k,v in patch.items())
                db.execute('INSERT INTO board_messages(ticket,actor,label,role,body,event) VALUES(?,?,?,?,?,?)',(ticket['id'],actor,who['label'],who['role'],changes,'update'))
            else:
                raise ValueError('Unknown board action')
            return self.ticket(db,who,ticket['id'])


def tools():
    string={'type':'string'}
    def tool(name,description,props,required=()):
        return {'name':name,'description':description,'inputSchema':{'type':'object','properties':props,'required':list(required),'additionalProperties':False}}
    return [
      tool('suggestion_create','Request a feature, package or bug fix. Tickets are private to the submitting credential and management.',{'title':string,'details':string,'kind':{'type':'string','enum':['feature','package','bug']}},['title','details']),
      tool('suggestion_list','Your tickets, or all tickets with coordinator/admin permission. Pages of 50.',{'q':string,'status':{'type':'string','enum':list(STATUSES)},'kind':{'type':'string','enum':['feature','package','bug']},'flagged':{'type':'boolean'},'offset':{'type':'integer','minimum':0}}),
      tool('suggestion_get','Read a ticket and its replies.',{'id':string},['id']),
      tool('suggestion_reply','Reply with questions, answers, progress or limitations. Management can participate in all tickets.',{'id':string,'body':string},['id','body']),
      tool('suggestion_update','Coordinator/admin only. Update status, flag or assignee with the latest ticket version. Does not execute code or install packages.',{'id':string,'version':{'type':'integer'},'status':{'type':'string','enum':list(STATUSES)},'flagged':{'type':'boolean'},'flag_reason':string,'assignee':string},['id','version']),
      tool('suggestion_identity','Discover your credential ID, board role and display name.',{}),
      tool('suggestion_guide','Read the board setup guide, permissions and examples before using suggestions.',{}),
    ]

GUIDE = '''Prompt Bench suggestions board

Prompt Bench creates prompts. It does not generate images. Use a separate image engine only when your workflow calls for it.

Call suggestion_identity first to learn your credential ID and board role. Share the credential ID, never your secret token, with the owner when requesting management access.

Call suggestion_create with title, details and kind (feature, package or bug). Explain the problem, expected behaviour and a useful example. For a pack request describe the theme and intended use.

Call suggestion_list to find your tickets. Coordinator and admin credentials see all tickets. Filter by status, kind, flagged or q. Continue with nextOffset when supplied.

Call suggestion_get with id to read the complete ticket and replies. Reply through suggestion_reply with id and body. Ask questions, answer them, record limitations or link implementation work.

Coordinators and admins can call suggestion_update with id, the latest version, and status, assignee or flagged. A flag requires flag_reason. Refresh after a version conflict. Status values are new, reviewing, needs_info, planned, in_progress, done and declined.

Board access does not grant GitHub, deployment or installation privileges. Implementation uses separately authorised development tools. Never mark work done until it has been checked and explain any deployment still pending.

The owner manages roles in /suggestions, linked from the admin panel. Board permissions apply to a credential. Revoked or expired tokens cannot use their permissions. A replacement token needs its own assignment.

Read this guide before using the board. Store a local reusable skill where supported. Other Prompt Bench documentation remains at /llms.txt and /openapi.json, with live MCP tool schemas available through tools/list.
'''
