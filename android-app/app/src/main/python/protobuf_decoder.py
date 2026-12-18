"""Minimal dynamic descriptor for Upstox Market Data Feed V3 protobuf payloads.

Field numbers/types follow Upstox's published MarketDataFeedV3.proto schema.
Unknown fields are safely ignored by protobuf, so Upstox can extend the feed.
"""
from google.protobuf import descriptor_pb2, descriptor_pool, message_factory

_F = descriptor_pb2.FieldDescriptorProto
_fd = descriptor_pb2.FileDescriptorProto()
_fd.name = "MarketDataFeedV3.proto"
_fd.package = "com.upstox.marketdatafeederv3udapi.rpc.proto"
_fd.syntax = "proto3"


def _enum(name, values):
    e = _fd.enum_type.add(); e.name = name
    for n, v in values:
        x = e.value.add(); x.name = n; x.number = v


def _msg(name):
    m = _fd.message_type.add(); m.name = name; return m


def _field(m, name, number, typ, *, repeated=False, type_name=None, oneof=None):
    f = m.field.add(); f.name = name; f.number = number; f.type = typ
    f.label = _F.LABEL_REPEATED if repeated else _F.LABEL_OPTIONAL
    if type_name: f.type_name = type_name
    if oneof is not None: f.oneof_index = oneof
    return f

_enum("Type", [("initial_feed", 0), ("live_feed", 1), ("market_info", 2)])
_enum("RequestMode", [("ltpc", 0), ("full_d5", 1), ("option_greeks", 2), ("full_d30", 3)])

m = _msg("LTPC")
_field(m, "ltp", 1, _F.TYPE_DOUBLE); _field(m, "ltt", 2, _F.TYPE_INT64)
_field(m, "ltq", 3, _F.TYPE_INT64); _field(m, "cp", 4, _F.TYPE_DOUBLE)

m = _msg("Quote")
_field(m, "bidQ", 1, _F.TYPE_INT64); _field(m, "bidP", 2, _F.TYPE_DOUBLE)
_field(m, "askQ", 3, _F.TYPE_INT64); _field(m, "askP", 4, _F.TYPE_DOUBLE)

m = _msg("MarketLevel")
_field(m, "bidAskQuote", 1, _F.TYPE_MESSAGE, repeated=True, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.Quote")

m = _msg("OptionGreeks")
for i, n in enumerate(("delta", "theta", "gamma", "vega", "rho"), 1): _field(m, n, i, _F.TYPE_DOUBLE)

m = _msg("OHLC")
_field(m, "interval", 1, _F.TYPE_STRING)
for i, n in enumerate(("open", "high", "low", "close"), 2): _field(m, n, i, _F.TYPE_DOUBLE)
_field(m, "vol", 6, _F.TYPE_INT64); _field(m, "ts", 7, _F.TYPE_INT64)

m = _msg("MarketOHLC")
_field(m, "ohlc", 1, _F.TYPE_MESSAGE, repeated=True, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.OHLC")

m = _msg("MarketFullFeed")
_field(m, "ltpc", 1, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.LTPC")
_field(m, "marketLevel", 2, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.MarketLevel")
_field(m, "optionGreeks", 3, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.OptionGreeks")
_field(m, "marketOHLC", 4, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.MarketOHLC")
for i, n, t in [(5,"atp",_F.TYPE_DOUBLE),(6,"vtt",_F.TYPE_INT64),(7,"oi",_F.TYPE_DOUBLE),(8,"iv",_F.TYPE_DOUBLE),(9,"tbq",_F.TYPE_DOUBLE),(10,"tsq",_F.TYPE_DOUBLE),(11,"iep",_F.TYPE_DOUBLE),(12,"rp",_F.TYPE_DOUBLE),(13,"ieq",_F.TYPE_INT64),(14,"iiqTotal",_F.TYPE_INT64),(15,"iiqM",_F.TYPE_INT64),(16,"casEligible",_F.TYPE_BOOL)]: _field(m,n,i,t)

m = _msg("IndexFullFeed")
_field(m, "ltpc", 1, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.LTPC")
_field(m, "marketOHLC", 2, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.MarketOHLC")

m = _msg("FullFeed")
m.oneof_decl.add().name = "FullFeedUnion"
_field(m, "marketFF", 1, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.MarketFullFeed", oneof=0)
_field(m, "indexFF", 2, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.IndexFullFeed", oneof=0)

m = _msg("FirstLevelWithGreeks")
_field(m, "ltpc", 1, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.LTPC")
_field(m, "firstDepth", 2, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.Quote")
_field(m, "optionGreeks", 3, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.OptionGreeks")
_field(m, "vtt", 4, _F.TYPE_INT64); _field(m, "oi", 5, _F.TYPE_DOUBLE); _field(m, "iv", 6, _F.TYPE_DOUBLE)

m = _msg("Feed")
m.oneof_decl.add().name = "FeedUnion"
_field(m, "ltpc", 1, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.LTPC", oneof=0)
_field(m, "fullFeed", 2, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.FullFeed", oneof=0)
_field(m, "firstLevelWithGreeks", 3, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.FirstLevelWithGreeks", oneof=0)
_field(m, "requestMode", 4, _F.TYPE_ENUM, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.RequestMode")

m = _msg("FeedResponse")
# map<string, Feed> feeds = 2
entry = m.nested_type.add(); entry.name = "FeedsEntry"; entry.options.map_entry = True
_field(entry, "key", 1, _F.TYPE_STRING)
_field(entry, "value", 2, _F.TYPE_MESSAGE, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.Feed")
_field(m, "type", 1, _F.TYPE_ENUM, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.Type")
_field(m, "feeds", 2, _F.TYPE_MESSAGE, repeated=True, type_name=".com.upstox.marketdatafeederv3udapi.rpc.proto.FeedResponse.FeedsEntry")
_field(m, "currentTs", 3, _F.TYPE_INT64)

_pool = descriptor_pool.Default()
try:
    _pool.Add(_fd)
except Exception:
    pass
FeedResponse = message_factory.GetMessageClass(_pool.FindMessageTypeByName("com.upstox.marketdatafeederv3udapi.rpc.proto.FeedResponse"))


def decode_feed(payload: bytes):
    message = FeedResponse()
    message.ParseFromString(payload)
    return message
