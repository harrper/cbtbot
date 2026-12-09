import asyncio
import json
import unittest
from unittest.mock import AsyncMock
from fastapi.testclient import TestClient
from main import RECEIPT_EMOJI, ALLOWED, BUTTERS_STYLE, OWNER, VIKA, State, authorized, Helper, app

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
        async def telegram(method, data):
            events.append((method, data))
            return {"message_id": 41} if method == "sendMessage" else True
        helper.say=say;helper.response=response;helper.telegram=telegram
        helper.latest_acknowledgment={}
        state.add(update(), acknowledge=True)
        self.assertIsNone(state.next(VIKA))
        await helper.acknowledge(VIKA, 1, 1)
        jid, message = state.next(VIKA)
        await helper.process(jid, message)
        self.assertEqual(events[0], ("setMessageReaction", {
            "chat_id": VIKA, "message_id": 1,
            "reaction": [{"type":"emoji", "emoji":RECEIPT_EMOJI}],
        }))
        model=next(e[2] for e in events if e[0]=="model")
        self.assertNotIn("OWNER PRIVATE CANARY",model)
        self.assertIn("VIKA OWN CONTEXT",model)
        self.assertEqual(events[-2],("say",VIKA,"Ответ: 7"))
        self.assertEqual(events[-1],("setMessageReaction",{
            "chat_id":VIKA, "message_id":1, "reaction":[],
        }))
        self.assertFalse(any(e[0] == "deleteMessage" for e in events))
        self.assertIsNone(state.ack_id(VIKA, 1))
        self.assertNotIn("Ответ: 7",json.dumps(state.history(OWNER)))
        state.db.close()

    async def test_reply_parts_send_in_order_and_clear_ack_after_first_message(self):
        from main import REPLY_BREAK

        state = State(":memory:")
        self.addCleanup(state.db.close)
        message = update()["message"]
        state.add(update(), acknowledge=True)
        state.record_ack(1, 41)
        helper = Helper.__new__(Helper)
        helper.state = state
        events = []

        async def telegram(method, data):
            events.append((method, data))
            return True

        helper.telegram = telegram
        text = f"Ой, правда?\n{REPLY_BREAK}\nРасскажи, как это было!"
        helper.response = AsyncMock(return_value={
            "output": [{"type": "message", "content": [{"type": "output_text", "text": text}]}]
        })
        await helper.process(1, message)
        self.assertEqual(events[1:], [
            ("sendMessage", {"chat_id": VIKA, "text": "Ой, правда?"}),
            ("deleteMessage", {"chat_id": VIKA, "message_id": 41}),
            ("sendMessage", {"chat_id": VIKA, "text": "Расскажи, как это было!"}),
        ])
        self.assertNotIn(REPLY_BREAK, json.dumps(state.history(VIKA)))


    async def test_retake_deletes_only_its_own_draft_after_replacement(self):
        from unittest.mock import patch
        from main import RETAKE
        state = State(":memory:")
        self.addCleanup(state.db.close)
        state.add(update())
        helper = Helper.__new__(Helper)
        helper.state = state
        helper.telegram = AsyncMock(side_effect=[True, {"message_id":71}, {"message_id":72}, True])
        helper.response = AsyncMock(return_value={"output":[{"type":"message","content":[
            {"type":"output_text","text":f"Я бы написал ей песню!\n{RETAKE}\nПогоди, лучше открытку."}
        ]}]})
        with patch("main.random.randrange", return_value=0), patch("main.asyncio.sleep", new=AsyncMock()) as pause:
            await helper.process(1, update()["message"])
        pause.assert_awaited_once()
        calls = [call.args for call in helper.telegram.await_args_list]
        self.assertEqual(calls[-3:], [
            ("sendMessage", {"chat_id":VIKA,"text":"Я бы написал ей песню!"}),
            ("sendMessage", {"chat_id":VIKA,"text":"Погоди, лучше открытку."}),
            ("deleteMessage", {"chat_id":VIKA,"message_id":71}),
        ])
        self.assertIsNone(state.ack_id(VIKA,1))
        self.assertNotIn("песню",json.dumps(state.history(VIKA),ensure_ascii=False))


class AudioTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.state = State(":memory:")
        self.addCleanup(self.state.db.close)
        self.helper = Helper.__new__(Helper)
        self.helper.state = self.state
        self.helper.download = AsyncMock(return_value=b"audio bytes")
        self.helper.say = AsyncMock()
        self.helper.telegram = AsyncMock()
        self.helper.response = AsyncMock(return_value={
            "output": [{"type": "message", "content": [{"type": "output_text", "text": "Четыре."}]}]
        })

    async def test_supported_audio_reaches_only_senders_conversation(self):
        from unittest.mock import patch

        self.state.remember(OWNER, "user", [{"type": "input_text", "text": "owner only"}])
        for kind in ("voice", "audio", "document"):
            with self.subTest(kind=kind):
                self.helper.response.reset_mock()
                self.helper.say.reset_mock()
                message = update(text="")["message"]
                message[kind] = {"file_id": kind, "mime_type": "audio/ogg"}
                with patch.object(self.helper, "transcribe", return_value="Сколько будет два плюс два?") as transcribe:
                    await self.helper.process(1, message)
                messages = self.helper.response.await_args.args[0]
                self.assertEqual(messages[-1]["content"], [
                    {"type": "input_text", "text": "Сколько будет два плюс два?"}
                ])
                self.assertNotIn("owner only", json.dumps(messages))
                self.assertEqual(self.helper.response.await_args.kwargs["uid"], VIKA)
                transcribe.assert_awaited_once_with(message[kind], kind == "voice", VIKA, 0)
                self.assertEqual(self.helper.say.await_args.args, (VIKA, "Четыре."))

    async def test_audio_too_large_is_rejected_before_download(self):
        message = update(text="")["message"]
        message["voice"] = {"file_id": "voice", "file_size": 16 * 1024 * 1024}
        await self.helper.process(1, message)
        self.helper.download.assert_not_awaited()
        self.helper.response.assert_not_awaited()

    async def test_media_receipt_is_temporary_and_can_be_replaced_by_negative_reaction(self):
        for kind, marker, final in (("voice", "", []), ("photo", " [[REACTION:👎]]", [{"type":"emoji","emoji":"👎"}])):
            with self.subTest(kind=kind):
                self.helper.telegram.reset_mock()
                self.helper.say.reset_mock()
                message = update(text="")["message"]
                message[kind] = {"file_id": "voice"} if kind == "voice" else [{"file_id":"photo"}]
                self.state.add(update())
                self.state.record_receipt(1, 21)
                self.helper.transcribe = AsyncMock(return_value="У меня получилось!")
                self.helper.response = AsyncMock(return_value={"output":[{"type":"message","content":[
                    {"type":"output_text","text":"Вот как." + marker}
                ]}]})
                await self.helper.process(1, message)
                self.helper.say.assert_awaited_once_with(VIKA, "Вот как.")
                reactions = [call.args[1] for call in self.helper.telegram.await_args_list
                             if call.args[0] == "setMessageReaction"]
                self.assertEqual(reactions, [
                    {"chat_id":VIKA,"message_id":21,"reaction":[{"type":"emoji","emoji":"👌"}]},
                    {"chat_id":VIKA,"message_id":21,"reaction":final},
                ])
                self.assertIsNone(self.state.receipt_id(VIKA,1))

    async def test_empty_and_cancelled_transcripts_never_reach_codex(self):
        from unittest.mock import patch

        message = update(text="")["message"]
        message["voice"] = {"file_id": "voice"}
        with patch.object(self.helper, "transcribe", return_value=""):
            await self.helper.process(1, message)
        self.assertIn("Не удалось разобрать речь", self.helper.say.await_args.args[1])
        self.helper.say.reset_mock()

        async def cancel_during_download(*args):
            self.state.cancel(VIKA)
            return b"audio bytes"

        self.helper.download.side_effect = cancel_during_download
        import os
        self.helper.client = AsyncMock()
        with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
            await self.helper.process(2, message)
        self.helper.client.post.assert_not_awaited()
        self.helper.response.assert_not_awaited()
        self.helper.say.assert_not_awaited()

    async def test_openai_request_preserves_voice_format_and_returns_text(self):
        import os
        import httpx
        from unittest.mock import patch

        def handle(request):
            self.assertEqual(str(request.url), "https://api.openai.com/v1/audio/transcriptions")
            self.assertEqual(request.headers["Authorization"], "Bearer test-key")
            self.assertIn(b'name="model"\r\n\r\ngpt-transcribe', request.content)
            self.assertIn(b'filename="message.ogg"', request.content)
            self.assertIn(b"audio bytes", request.content)
            return httpx.Response(200, json={"text": " Два плюс два. "})

        async with httpx.AsyncClient(transport=httpx.MockTransport(handle)) as client:
            self.helper.client = client
            with patch.dict(os.environ, {"OPENAI_API_KEY": "test-key"}):
                result = await self.helper.transcribe({"file_id": "voice"}, True, VIKA, 0)
        self.assertEqual(result, "Два плюс два.")


class StickerTests(unittest.IsolatedAsyncioTestCase):
    async def test_sticker_only_after_reply_and_at_most_once_per_chat(self):
        from unittest.mock import patch
        from main import BUTTERS_STICKER_IDS, BUTTERS_STICKER_PACK

        state = State(":memory:")
        self.addCleanup(state.db.close)
        helper = Helper.__new__(Helper)
        helper.state = state
        helper.butters_stickers = None
        helper.last_sticker_at = {}
        helper.last_sticker = {}
        helper.sticker_lock = asyncio.Lock()
        helper.say = AsyncMock()
        helper.telegram = AsyncMock(side_effect=[
            None, {"stickers": [
                {"file_id": "butters-annoyed", "file_unique_id": BUTTERS_STICKER_IDS["annoyed"][0]},
                {"file_id": "butters-happy", "file_unique_id": BUTTERS_STICKER_IDS["happy"][0]},
            ]}, True, None
        ])
        helper.response = AsyncMock(return_value={
            "output": [{"type": "message", "content": [
                {"type": "output_text", "text": "Эй, так нечестно!\n[[BUTTERS_STICKER:annoyed]]"}
            ]}]
        })
        with patch("main.random.randrange", return_value=0):
            await helper.process(1, update()["message"])
            await helper.process(2, update()["message"])
        self.assertEqual(helper.say.await_args.args, (VIKA, "Эй, так нечестно!"))
        self.assertNotIn("BUTTERS_STICKER", json.dumps(state.history(VIKA)))
        commands = [call.args for call in helper.telegram.await_args_list]
        self.assertIn(("getStickerSet", {"name": BUTTERS_STICKER_PACK}), commands)
        self.assertEqual([call for call in commands if call[0] == "sendSticker"],
                         [("sendSticker", {"chat_id": VIKA, "sticker": "butters-annoyed"})])


class AcknowledgmentTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self):
        self.state = State(":memory:")
        self.addCleanup(self.state.db.close)
        self.helper = Helper.__new__(Helper)
        self.helper.state = self.state
        self.helper.latest_acknowledgment = {}

    async def test_reaction_does_not_restore_cancelled_job(self):
        self.helper.telegram = AsyncMock(return_value=True)
        self.state.add(update(number=1), acknowledge=True)
        self.state.cancel(VIKA)
        await self.helper.acknowledge(VIKA, 1, 21)
        self.assertIsNone(self.state.next(VIKA))
        self.assertEqual(self.state.finished_acks(VIKA), [(1,)])
        await self.helper.remove_finished_acks(VIKA)
        calls = [call.args for call in self.helper.telegram.await_args_list]
        self.assertEqual(calls, [
            ("setMessageReaction", {"chat_id":VIKA,"message_id":21,"reaction":[{"type":"emoji","emoji":"👀"}]}),
            ("setMessageReaction", {"chat_id":VIKA,"message_id":21,"reaction":[]}),
        ])
        self.assertEqual(self.state.finished_acks(VIKA), [])

    async def test_ack_failure_still_releases_job(self):
        self.helper.telegram = AsyncMock(side_effect=RuntimeError("Telegram unavailable"))
        self.state.add(update(), acknowledge=True)
        await self.helper.acknowledge(VIKA, 1, 1)
        self.assertEqual(self.state.next(VIKA)[0], 1)
        self.assertIsNone(self.state.ack_id(VIKA, 1))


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
            self.assertEqual(args[1], [{"type": "text", "text": BUTTERS_STYLE},
                                       {"type": "text", "text": "new task"}])
            self.assertNotIn("old context",json.dumps(args))
            self.assertIn("answer",json.dumps(answer))
        state.db.close()
    async def test_unknown_user_cannot_reach_local_agent(self):
        from main import Broker
        with self.assertRaises(RuntimeError):
            await Broker().request(999,[{"type":"text","text":"hello"}],0)
