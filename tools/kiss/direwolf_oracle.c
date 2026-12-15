// Uses unmodified Dire Wolf implementations as an independent byte-level oracle.
#include <stddef.h>

#include "ax25_pad.h"
#include "ax25_pad2.h"
#include "direwolf.h"
#include "kiss_frame.h"
#include <assert.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static unsigned char expected[4096];
static int expected_length, callbacks;

void kiss_process_msg(unsigned char *message, int length, int debug, struct kissport_status_s *status, int client,
                      void (*sendfun)(int, int, unsigned char *, int, struct kissport_status_s *, int))
{
    (void)debug;
    (void)status;
    (void)client;
    (void)sendfun;
    assert(length == expected_length + 1);
    assert(message[0] == 0);
    assert(memcmp(message + 1, expected, expected_length) == 0);
    ++callbacks;
}

static int read_file(const char *path, unsigned char *buffer, size_t capacity)
{
    FILE *file = fopen(path, "rb");
    assert(file);
    size_t length = fread(buffer, 1, capacity, file);
    assert(!ferror(file) && feof(file));
    assert(fclose(file) == 0);
    return (int)length;
}

int main(int argc, char **argv)
{
    assert(argc == 6);
    unsigned char payload[4096], kiss[8192], packed[8192], encoded[8192], type_and_frame[4097];
    int payload_length = read_file(argv[3], payload, sizeof(payload));
    expected_length = read_file(argv[4], expected, sizeof(expected));
    int kiss_length = read_file(argv[5], kiss, sizeof(kiss));
    char addresses[AX25_MAX_ADDRS][AX25_MAX_ADDR_LEN] = {{0}};
    snprintf(addresses[0], AX25_MAX_ADDR_LEN, "%s", argv[2]);
    snprintf(addresses[1], AX25_MAX_ADDR_LEN, "%s", argv[1]);
    packet_t generated = ax25_u_frame(addresses, 2, cr_cmd, frame_type_U_UI, 0, 0xf0, payload, payload_length);
    assert(generated);
    int packed_length = ax25_pack(generated, packed);
    assert(packed_length == expected_length && memcmp(packed, expected, packed_length) == 0);
    ax25_delete(generated);

    alevel_t level = {0};
    packet_t decoded = ax25_from_frame(expected, expected_length, level);
    assert(decoded && ax25_get_num_addr(decoded) == 2);
    char address[AX25_MAX_ADDR_LEN];
    ax25_get_addr_with_ssid(decoded, AX25_SOURCE, address);
    assert(strcmp(address, argv[1]) == 0);
    ax25_get_addr_with_ssid(decoded, AX25_DESTINATION, address);
    assert(strcmp(address, argv[2]) == 0);
    cmdres_t cr;
    char description[128];
    int pf, nr, ns;
    assert(ax25_frame_type(decoded, &cr, description, &pf, &nr, &ns) == frame_type_U_UI);
    assert(cr == cr_cmd && pf == 0 && ax25_get_pid(decoded) == 0xf0);
    unsigned char *info;
    assert(ax25_get_info(decoded, &info) == payload_length);
    assert(memcmp(info, payload, payload_length) == 0);
    ax25_delete(decoded);

    type_and_frame[0] = 0;
    memcpy(type_and_frame + 1, expected, expected_length);
    int encoded_length = kiss_encapsulate(type_and_frame, expected_length + 1, encoded);
    assert(encoded_length == kiss_length && memcmp(encoded, kiss, kiss_length) == 0);
    kiss_frame_t stream = {0};
    for (int i = 0; i < kiss_length; ++i)
        kiss_rec_byte(&stream, kiss[i], 0, NULL, 0, NULL);
    assert(callbacks == 1);
    puts("Dire Wolf AX.25 encode/decode and KISS encode/stream decode match");
    return 0;
}
