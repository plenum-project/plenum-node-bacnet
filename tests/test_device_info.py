"""A device whose I-Am never reaches this host is still read.

Found polling 42 devices behind routers on another subnet: every device on seven of twelve MS/TP networks
polled "no response" while answering a direct read in under 400 ms. bacpypes3's BatchRead sends a Who-Is to
a device it has no device info for, and with no I-Am back reports "no response" for every point without
sending a read. Those devices answer a Who-Is with a broadcast I-Am, which their router puts on its own
subnet. A capture showed the Who-Is going out each poll, nothing coming back, and no read ever sent."""
import asyncio
from types import SimpleNamespace

from bacpypes3.apdu import IAmRequest
from bacpypes3.pdu import Address
from bacpypes3.primitivedata import ObjectIdentifier

from protocol_proxy.protocol.bacnet.bacnet import BACnet


class _Cache:
    def __init__(self):
        self.info = {}

    async def get_device_info(self, address):
        return self.info.get(address)

    async def set_device_info(self, apdu):
        assert isinstance(apdu, IAmRequest)
        self.info[apdu.pduSource] = apdu
        return apdu


class _App:
    """Answers reads of the device object; `i_ams` is what a Who-Is brings back; `dead` answers nothing."""

    def __init__(self, i_ams=(), dead=False, instance=3160105):
        self.device_info_cache = _Cache()
        self.i_ams, self.dead, self.instance = list(i_ams), dead, instance
        self.who_is_calls, self.reads = 0, []

    async def who_is(self, low=None, high=None, address=None):
        self.who_is_calls += 1
        return self.i_ams

    async def read_property(self, address, objid, prop, index=None):
        self.reads.append((str(address), (str(objid[0]), int(objid[1])), prop))
        if self.dead:
            raise RuntimeError('no response')
        return {'object-identifier': ObjectIdentifier(('device', self.instance)),
                'max-apdu-length-accepted': 480, 'segmentation-supported': 'no-segmentation',
                'vendor-identifier': 16}[prop]


def _proxy(app):
    p = SimpleNamespace(app=app, known_instances={}, silent_until={},
                        WILDCARD_DEVICE_INSTANCE=BACnet.WILDCARD_DEVICE_INSTANCE,
                        SILENT_RETRY_SECONDS=BACnet.SILENT_RETRY_SECONDS)
    p.remember_instance = lambda a, i: BACnet.remember_instance(p, a, i)
    p.ensure_device_info = lambda a: BACnet.ensure_device_info(p, a)
    return p


def test_no_i_am_the_device_object_is_asked_and_the_device_is_known():
    app = _App()
    p = _proxy(app)
    assert asyncio.run(p.ensure_device_info('31601:5')) is True
    info = app.device_info_cache.info[Address('31601:5')]
    assert info.iAmDeviceIdentifier[1] == 3160105 and info.maxAPDULengthAccepted == 480
    # the instance was not known: the wildcard asks the device which it is
    assert app.reads[0] == ('31601:5', ('device', 4194303), 'object-identifier')
    # known now: nothing more is sent for the next poll
    assert asyncio.run(p.ensure_device_info('31601:5')) is True
    assert app.who_is_calls == 1 and len(app.reads) == 4


def test_the_instance_the_driver_named_is_the_one_asked():
    app = _App()
    p = _proxy(app)
    p.remember_instance('31601:5', 3160105)
    asyncio.run(p.ensure_device_info('31601:5'))
    assert app.reads[0] == ('31601:5', ('device', 3160105), 'object-identifier')


def test_an_i_am_that_arrives_is_used_and_nothing_is_read():
    i_am = IAmRequest(iAmDeviceIdentifier=ObjectIdentifier(('device', 3160203)), maxAPDULengthAccepted=480,
                      segmentationSupported='no-segmentation', vendorID=127)
    i_am.pduSource = Address('31602:3')
    app = _App(i_ams=[i_am])
    assert asyncio.run(_proxy(app).ensure_device_info('31602:3')) is True
    assert app.reads == [] and app.device_info_cache.info[Address('31602:3')] is i_am


def test_a_device_that_answers_nothing_is_left_alone_for_a_while():
    app = _App(dead=True)
    p = _proxy(app)
    assert asyncio.run(p.ensure_device_info('31601:9')) is False
    assert asyncio.run(p.ensure_device_info('31601:9')) is False
    assert app.who_is_calls == 1 and len(app.reads) == 1     # the second poll sent nothing


def test_a_batch_for_a_device_that_cannot_be_known_says_no_response_per_point():
    app = _App(dead=True)
    p = _proxy(app)
    out = asyncio.run(BACnet.batch_read(p, '31601:9', {'a': {}, 'b': {}}))
    assert set(out) == {'a', 'b'} and all(str(v) == 'no response' for v in out.values())
