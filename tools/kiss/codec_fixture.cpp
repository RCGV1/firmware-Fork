#include "mesh/transport/Ax25UiCodec.h"
#include "mesh/transport/KissCodec.h"
#include <cstdio>

using namespace meshtastic::transport;

int main(int argc, char **argv)
{
    if (argc != 6) {
        fprintf(stderr, "Usage: codec_fixture SOURCE DEST INPUT AX25_OUT KISS_OUT\n");
        return 2;
    }
    Ax25UiCodec::Address source, destination;
    if (!Ax25UiCodec::parseAddress(argv[1], source) || !Ax25UiCodec::parseAddress(argv[2], destination))
        return 2;
    FILE *input = fopen(argv[3], "rb");
    if (!input)
        return 2;
    uint8_t payload[Ax25UiCodec::MAX_INFORMATION_LENGTH + 1];
    size_t length = fread(payload, 1, sizeof(payload), input);
    bool failed = ferror(input);
    fclose(input);
    uint8_t ax25[Ax25UiCodec::MAX_FRAME_LENGTH], kiss[2 * Ax25UiCodec::MAX_FRAME_LENGTH + 4];
    size_t ax25Length, kissLength;
    if (failed ||
        Ax25UiCodec::encode(destination, source, payload, length, ax25, sizeof(ax25), ax25Length) != Ax25UiCodec::Result::Ok ||
        KissCodec::encode(0, ax25, ax25Length, kiss, sizeof(kiss), kissLength) != KissCodec::Result::Ok)
        return 1;
    for (int i = 0; i < 2; ++i) {
        FILE *output = fopen(argv[4 + i], "wb");
        if (!output)
            return 2;
        const auto *data = i ? kiss : ax25;
        size_t size = i ? kissLength : ax25Length;
        failed = fwrite(data, 1, size, output) != size;
        failed |= fclose(output) != 0;
        if (failed)
            return 2;
    }
    return 0;
}
