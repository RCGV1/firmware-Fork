// Adapt only gen_packets' text input; all HDLC/FCS/AFSK/WAV generation remains Dire Wolf's.
#include <stddef.h>

#include "ax25_pad.h"
#include "direwolf.h"
#include <assert.h>
#include <stdio.h>

static unsigned char raw[4096];
static int raw_length;
extern int direwolf_gen_main(int argc, char **argv);

packet_t kiss_raw_from_text_debug(char *ignored, int strict, char *file, int line)
{
    (void)ignored;
    (void)strict;
    (void)file;
    (void)line;
    alevel_t level = {0};
    return ax25_from_frame(raw, raw_length, level);
}

int main(int argc, char **argv)
{
    assert(argc == 4);
    FILE *input = fopen(argv[1], "rb");
    assert(input);
    raw_length = (int)fread(raw, 1, sizeof(raw), input);
    assert(feof(input) && !ferror(input));
    assert(fclose(input) == 0);
    char *arguments[] = {"direwolf_raw_generator", "-B", "1200", "-o", argv[2], argv[3], NULL};
    return direwolf_gen_main(6, arguments);
}
