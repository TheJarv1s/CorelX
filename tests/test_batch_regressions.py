import unittest
from corelx.draw import matches_native_state

class NativeStateTests(unittest.TestCase):
    def test_exact_hash_can_reappear_after_transient_reserialization(self):
        expected = (("content/data/page1.dat", b"original"),)
        alternatives = iter([(("content/data/page1.dat", b"transient"),), expected])
        self.assertTrue(matches_native_state(expected, lambda: next(alternatives)))

    def test_never_accepts_a_persistently_different_hash(self):
        expected = (("content/data/page1.dat", b"original"),)
        calls = []
        def read():
            calls.append(1)
            return (("content/data/page1.dat", b"changed"),)
        self.assertFalse(matches_native_state(expected, read))
        self.assertEqual(len(calls), 3)


from types import SimpleNamespace
from unittest.mock import Mock, patch
import httpx
from corelx import batch
from corelx.model import BATCH_BYTES, Fault, validate
from corelx.jobs import Jobs
from corelx.rest import application
from corelx.worker import Ticket

class BatchSafetyTests(unittest.TestCase):
    def test_limit_applies_before_validation_and_com(self):
        with self.assertRaises(Fault) as ctx:
            validate("create_shapes_batch", {"asset":"a" * BATCH_BYTES}, True)
        self.assertEqual(ctx.exception.code, "LIMIT")

    def test_optimization_restored_if_command_group_begin_fails(self):
        app = Mock()
        app.Optimization = False
        doc = Mock()
        doc.ActivePage.Shapes.Count = 0
        doc.ActivePage.SizeWidth = doc.ActivePage.SizeHeight = 20
        doc.BeginCommandGroup.side_effect = RuntimeError("begin failed")
        service = SimpleNamespace(draw=SimpleNamespace(app=app), assets=Mock())
        record = SimpleNamespace(doc=doc, blocked=False)
        shape = validate("create_shapes_batch", {"doc_id":"a"*32,"revision":0,"shapes":[{"type":"rect","x_mm":1,"y_mm":1,"width_mm":2,"height_mm":2}]},True)
        with self.assertRaises(RuntimeError):
            batch.create(service, record, shape)
        self.assertFalse(app.Optimization)
        self.assertTrue(record.blocked)
        doc.EndCommandGroup.assert_not_called()

    def test_optimization_restored_if_command_group_end_fails(self):
        app = Mock()
        app.Optimization = True
        doc = Mock()
        doc.ActivePage.Shapes.Count = 0
        doc.ActivePage.SizeWidth = doc.ActivePage.SizeHeight = 20
        doc.EndCommandGroup.side_effect = RuntimeError("end failed")
        service = SimpleNamespace(draw=SimpleNamespace(app=app), assets=Mock(), finish=Mock())
        record = SimpleNamespace(doc=doc, blocked=False, files=SimpleNamespace(root="test-output"))
        shape = validate("create_shapes_batch", {"doc_id":"a"*32,"revision":0,"shapes":[{"type":"rect","x_mm":1,"y_mm":1,"width_mm":2,"height_mm":2}]},True)
        with patch("corelx.batch.import_shapes", return_value={"created_count":1}):
            with self.assertRaises(RuntimeError):
                batch.create(service, record, shape)
        self.assertTrue(app.Optimization)
        self.assertTrue(record.blocked)
        service.finish.assert_not_called()

class HttpBatchLimitTests(unittest.IsolatedAsyncioTestCase):
    async def test_batch_can_exceed_64k_but_ordinary_requests_cannot(self):
        worker=Mock()
        worker.submit.side_effect=lambda *_: Ticket()
        jobs=Jobs(worker,write=True)
        token="test-token-"*4
        headers={"Authorization":"Bearer "+token,"Idempotency-Key":"job-1","X-CorelX-Instance":jobs.instance}
        async with httpx.AsyncClient(base_url="http://127.0.0.1",transport=httpx.ASGITransport(app=application(jobs,token),client=("127.0.0.1",10)),headers=headers) as client:
            rect={"type":"rect","x_mm":1,"y_mm":1,"width_mm":2,"height_mm":2}
            body={"operation":"create_shapes_batch","args":{"doc_id":"a"*32,"revision":0,"shapes":[rect]*1200}}
            response=await client.post("/v1/jobs",json=body)
            self.assertEqual(response.status_code,202,response.text)
            self.assertEqual(len(worker.submit.call_args.args[1]["shapes"]),1200)
            response=await client.post("/v1/jobs",json={"operation":"health","args":{"extra":"x"*65537}})
            self.assertEqual(response.status_code,413)
            response=await client.post("/v1/jobs",content=b"x"*(BATCH_BYTES+1),headers={"Content-Type":"application/json"})
            self.assertEqual(response.status_code,413)
            worker.submit.assert_called_once()


class LegacyBatchSchemaTests(unittest.TestCase):
    def test_existing_kind_fill_name_radius_layer_label_are_accepted(self):
        a=validate("create_shapes_batch",{"doc_id":"a"*32,"revision":0,"label":"Legacy batch","layer_name":"Layer 1",
             "shapes":[{"kind":"rect","x_mm":1,"y_mm":1,"width_mm":5,"height_mm":3,"radius_mm":1,
                        "name":"legacy box","apply_fill":True,"fill":{"r":2,"g":3,"b":4},"outline":{"color":None}}]},True)
        item=a.shapes[0]
        self.assertEqual((a.label,a.layer_name,item.type,item.name,item.radius_mm),("Legacy batch","Layer 1","rect","legacy box",1))
        self.assertEqual(item.fill.color.model_dump(),{"r":2,"g":3,"b":4})
        self.assertIsNone(item.outline)

    def test_legacy_and_current_discriminators_cannot_be_conflicting(self):
        with self.assertRaises(Fault):
            validate("create_shapes_batch",{"doc_id":"a"*32,"revision":0,"shapes":[{"type":"rect","kind":"ellipse","x_mm":1,"y_mm":1,"width_mm":1,"height_mm":1}]},True)


class BatchRollbackTests(unittest.TestCase):
    def test_partial_style_failure_rolls_back_and_never_finishes(self):
        app=Mock()
        app.Optimization=False
        doc=Mock()
        app.ActiveDocument=doc
        doc.ActivePage.Shapes.Count=1
        doc.ActivePage.SizeWidth=doc.ActivePage.SizeHeight=20
        draw=Mock(app=app)
        draw.snapshot.return_value=("baseline",)
        service=SimpleNamespace(draw=draw, assets=Mock(), finish=Mock())
        record=SimpleNamespace(doc=doc, blocked=False, state=("baseline",), files=SimpleNamespace(root="test-output"))
        a=validate("create_shapes_batch",{"doc_id":"a"*32,"revision":0,"shapes":[{"type":"rect","x_mm":1,"y_mm":1,"width_mm":2,"height_mm":2}]},True)
        def fail(*_):
            doc.ActivePage.Shapes.Count=2
            raise RuntimeError("style assignment failed")
        def undo():
            doc.ActivePage.Shapes.Count=1
        doc.Undo.side_effect=undo
        with patch("corelx.batch.import_shapes",side_effect=fail):
            with self.assertRaises(Fault) as ctx:
                batch.create(service,record,a)
        self.assertEqual(ctx.exception.code,"BATCH_FAILED")
        self.assertEqual(doc.ActivePage.Shapes.Count,1)
        self.assertFalse(record.blocked)
        self.assertFalse(app.Optimization)
        doc.Undo.assert_called_once()
        service.finish.assert_not_called()


class CliCleanupTests(unittest.TestCase):
    def test_waits_for_cleanup_after_success_but_not_unknown_timeout(self):
        from corelx.__main__ import main
        from contextlib import redirect_stdout
        from io import StringIO
        for result, wait in [({"ok":True,"data":{}}, True),
                             ({"ok":False,"error":{"code":"TIMEOUT","message":"unknown"}}, False)]:
            with self.subTest(wait=wait):
                worker=Mock()
                worker.call.return_value=result
                with patch("corelx.__main__.worker",return_value=worker), patch("sys.argv",["corelx","health"]), redirect_stdout(StringIO()):
                    main()
                worker.close.assert_called_once_with(wait=wait)
