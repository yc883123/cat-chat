"""Member revision history must preserve the source of downstream work."""
import io
import random
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace

from PIL import Image
from naiba.core.history import encode_image_for_model
from naiba.crew.runtime_member import originals
from naiba.storage.store import ChatStorage
from naiba.crew.store import CrewStore
from naiba.app import NaibaChatApp


class MemberRevisionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.storage = ChatStorage(self.root / 'chat.db')
        self.app = NaibaChatApp.__new__(NaibaChatApp)
        self.app.storage = self.storage
        self.cid = self.storage.create_conversation('成员')['id']
        crew = CrewStore(self.storage).save_config('', {'request_id':'create'}, '组', {}, [])
        with self.storage._connect() as db:
            db.execute("UPDATE conversations SET conv_kind='crew_member' WHERE id=?", (self.cid,))
            db.execute('INSERT INTO crew_member_sessions VALUES(?,?,?,?)', (crew['id'],'writer',self.cid,1))

    def edit(self, message_id):
        reply, code = self.app._edit_message({'conversation_id':self.cid, 'message_id':message_id})
        self.assertEqual(code, 200, reply)
        return reply

    def test_used_turn_drives_same_member_append_and_keeps_original_media(self):
        source = self.storage.add_message(self.cid,'user','出第一版提示词',{'attachments':[{'name':'参考.png'}]})
        output = self.storage.add_message(self.cid,'assistant','第一版',{'attachments':[{'name':'生成.png'}]})
        reply = self.edit(source['id'])
        self.assertTrue(reply['append_revision'])
        self.assertEqual(reply['revision_of_message_id'], source['id'])
        self.assertEqual(reply['removed'],0)
        self.assertEqual(reply['attachments'],[{'name':'参考.png'}])
        self.assertEqual([m['id'] for m in self.storage.get_conversation(self.cid)['messages']], [source['id'],output['id']])
        with self.assertRaises(ValueError):
            self.storage.delete_message(self.cid,source['id'],'turn')
        later = self.storage.add_message(self.cid,'user','下一条闲聊')
        self.storage.add_message(self.cid,'assistant','答复')
        self.assertEqual(self.edit(later['id'])['removed'],2)

    def test_job_protects_parent_turn_before_media_writeback(self):
        source = self.storage.add_message(self.cid, 'user', '出图')
        with self.storage._connect() as db:
            db.execute('''INSERT INTO background_tasks(id,conversation_id,kind,status,message,input_message_id,created_at,updated_at)
                VALUES('run',?,'chat','completed','',?,1,1)''',(self.cid,source['id']))
            db.execute('''INSERT INTO background_tasks(id,conversation_id,kind,status,message,parent_job_id,created_at,updated_at)
                VALUES('job',?,'comfyui','queued','','run',2,2)''',(self.cid,))
        self.assertTrue(self.edit(source['id'])['append_revision'])

    def test_image_uses_the_same_bytes_as_normal_conversation(self):
        path = self.root / 'sample.png'
        Image.frombytes('RGB',(1200,1000),random.Random(12).randbytes(3600000)).save(path)
        self.assertGreater(path.stat().st_size, 2 * 1024 * 1024)
        record = {'name':'sample.png','mime':'image/png','path':str(path)}
        ctx = SimpleNamespace(originals=lambda *,can_use: [record] if can_use(record) else [])
        data = originals(ctx,{'supports_images':True})
        self.assertEqual(data,[encode_image_for_model(str(path))])
        self.assertEqual(data[0]['media_type'],'image/jpeg')
