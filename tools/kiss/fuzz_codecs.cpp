#include "mesh/transport/Ax25UiCodec.h"
#include "mesh/transport/KissCodec.h"
#include <cstdlib>
#include <cstring>

using namespace meshtastic::transport;

extern "C" int LLVMFuzzerTestOneInput(const uint8_t *data, size_t size)
{
    Ax25UiCodec::FrameView view;
    Ax25UiCodec::decode(data, size, view);
    uint8_t storage[272];
    KissParser parser(storage, sizeof(storage));
    for (size_t i = 0; i < size; ++i) {
        if (parser.feed(data[i]) == KissParser::Event::Frame && parser.size() > sizeof(storage))
            abort();
    }
    if (size <= 256) {
        uint8_t encoded[520];
        size_t written;
        uint8_t port = size ? data[0] & 15 : 0;
        if (KissCodec::encode(port, data, size, encoded, sizeof(encoded), written) != KissCodec::Result::Ok)
            abort();
        parser.reset();
        bool received = false;
        for (size_t i = 0; i < written; ++i) {
            if (parser.feed(encoded[i]) == KissParser::Event::Frame) {
                if (parser.port() != port || parser.size() != size || (size && memcmp(data, parser.data(), size)))
                    abort();
                received = true;
            }
        }
        if (!received)
            abort();
    }
    return 0;
}
