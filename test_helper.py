import asyncio
import json
import unittest
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient
from main import ALLOWED, OWNER, VIKA, State, authorized, Helper, app

def update(uid=VIKA, number=1, text="hello", chat_type="private"):
    return {"update_id":number,"message":{"message_id":number,"text":text,"from":{"id":uid},"chat":{"id":uid,"type":chat_type}}}

class SecurityTests(unittest.TestCase):
    def setUp(self):
        self.state=State(":memory:")
    def tearDown(self):
        self.state.db.close()
    def test_exact_allowlist_and_private_only(self):
        self.assertEqual(ALLOWED,frozenset({222631244,6771454813}))
        self.assertTrue(authorized(update()["message"]))
        self.assertFalse(authorized(update(999)["message"]))
        self.assertFalse(authorized(update(chat_type="group")["message"]))
        msg=update()["message"];msg["chat"]["id"]=OWNER
        self.assertFalse(authorized(msg))
    def test_reject_before_persistence_and_deduplicate(self):
        self.assertFalse(self.state.add(update(999)))
        self.assertTrue(self.state.add(update()))
        self.assertFalse(self.state.add(update()))
        self.assertEqual(self.state.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],1)
    def test_history_isolation_and_clear(self):
        self.state.remember(OWNER,"user",[{"type":"input_text","text":"private owner context"}])
        self.assertEqual(self.state.history(VIKA),[])
        self.state.remember(VIKA,"user",[{"type":"input_text","text":"math"}])
        self.state.cancel(VIKA,clear=True)
        self.assertEqual(self.state.history(VIKA),[])
        self.assertIn("private owner context",json.dumps(self.state.history(OWNER)))
    def test_cancel_only_own_queue(self):
        self.state.add(update(VIKA,1)); self.state.add(update(OWNER,2))
        epoch=self.state.epoch(VIKA)
        self.state.cancel(VIKA)
        self.assertGreater(self.state.epoch(VIKA),epoch)
        self.assertIsNone(self.state.next(VIKA))
        self.assertEqual(self.state.next(OWNER)[0],2)
    def test_response_decoding(self):
        text,images=Helper.output({"output":[{"type":"message","content":[{"type":"output_text","text":"x = 5"}]}]})
        self.assertEqual(text,"x = 5");self.assertEqual(images,[])

class ConversationTests(unittest.IsolatedAsyncioTestCase):
    async def test_vika_task_acknowledged_and_owner_context_never_sent(self):
        state=State(":memory:")
        state.remember(OWNER,"user",[{"type":"input_text","text":"OWNER PRIVATE CANARY"}])
        state.remember(VIKA,"user",[{"type":"input_text","text":"VIKA OWN CONTEXT"}])
        helper=Helper.__new__(Helper);helper.state=state
        events=[]
        async def say(uid,text):
            events.append(("say",uid,text))
        async def response(messages,image=False,**kwargs):
            events.append(("model",VIKA,json.dumps(messages)))
            return {"output":[{"type":"message","content":[{"type":"output_text","text":"Ответ: 7"}]}]}
        helper.say=say;helper.response=response;helper.telegram=AsyncMock()
        await helper.process(1,update()["message"])
        self.assertEqual(events[0],("say",VIKA,"Задачу приняла, вернусь с ответом"))
        model=next(e[2] for e in events if e[0]=="model")
        self.assertNotIn("OWNER PRIVATE CANARY",model)
        self.assertIn("VIKA OWN CONTEXT",model)
        self.assertEqual(events[-1],("say",VIKA,"Ответ: 7"))
        self.assertNotIn("Ответ: 7",json.dumps(state.history(OWNER)))
        state.db.close()

class WebhookTests(unittest.IsolatedAsyncioTestCase):
    async def test_forgery_and_unknown_user(self):
        import httpx
        class Fake: secret="a"*40
        fake=Fake();fake.state=State(":memory:");fake.say=AsyncMock()
        app.state.helper=fake
        async with httpx.AsyncClient(transport=httpx.ASGITransport(app=app),base_url="http://test") as client:
            r=await client.post("/telegram/webhook",json=update())
            self.assertEqual(r.status_code,403)
            r=await client.post("/telegram/webhook",json=update(999),headers={"x-telegram-bot-api-secret-token":fake.secret})
            self.assertEqual(r.status_code,200)
            self.assertEqual(fake.state.db.execute("SELECT COUNT(*) FROM jobs").fetchone()[0],0)
            fake.say.assert_not_awaited()
        fake.state.db.close()

if __name__=="__main__":
    unittest.main()

class RelayTests(unittest.IsolatedAsyncioTestCase):
    async def test_no_api_call_and_current_message_only(self):
        from unittest.mock import patch
        from main import broker
        state=State(":memory:")
        helper=Helper.__new__(Helper);helper.state=state;helper.hydrate=AsyncMock(side_effect=lambda m:m)
        messages=[{"role":"user","content":[{"type":"input_text","text":"old context MUST STAY HERE"}]},
            {"role":"user","content":[{"type":"input_text","text":"new task"}]}]
        with patch.object(broker,"request",new=AsyncMock(return_value={"text":"answer","images":[]})) as request:
            answer=await helper.response(messages,uid=VIKA)
            args=request.await_args.args
            self.assertEqual(args[0],VIKA)
            self.assertEqual(args[1],[{"type":"text","text":"new task"}])
            self.assertNotIn("old context",json.dumps(args))
            self.assertIn("answer",json.dumps(answer))
        state.db.close()
    async def test_unknown_user_cannot_reach_local_agent(self):
        from main import Broker
        with self.assertRaises(RuntimeError):
            await Broker().request(999,[{"type":"text","text":"hello"}],0)
