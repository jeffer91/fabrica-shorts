const test=require('node:test'),assert=require('node:assert/strict'),fs=require('node:fs'),{stripTypeScriptTypes}=require('node:module'),{Script}=require('node:vm');
for(const file of ['publicador-worker','publicador-importer']) test(file+' parses',()=>{
 const s=fs.readFileSync('supabase/functions/'+file+'/index.ts','utf8');
 new Script(stripTypeScriptTypes(s,{mode:'transform'}).replace(/^import .*;$/gm,''));
});
test('import dedup and slot guard are transactional',()=>{
 const s=fs.readFileSync('supabase/migrations/20261222074000_publication_guard.sql','utf8');
 assert.match(s,/pg_advisory_xact_lock\(hashtextextended\(k,0\)\)/);
 assert.match(s,/private\.slot_covered\(s\.publish_at\)/);
});
test('inbox is not a publication and retry preserves remote state',()=>{
 const s=fs.readFileSync('supabase/functions/publicador-worker/index.ts','utf8');
 assert.match(s,/SEND_TO_USER_INBOX.*throw new PubError/);
 assert.match(s,/state: pub\.state \?\? \{\}/);
 assert.match(s,/submission_uncertain/);
});
