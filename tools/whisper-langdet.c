// whisper-langdet: print whisper.cpp's language-detection probabilities for 16 kHz mono 16-bit WAV files.
//
// whisper-cli only reports the single most likely language. To keep sleep-talk transcripts to Arabic or English we
// need the probability of *each* language, so this tiny helper calls whisper_lang_auto_detect() directly.
// Built by setup.sh against the static libraries of the whisper.cpp build. Output, one line per file:
//     <path>	<top language>	<top probability>	<lang>=<prob>	<lang>=<prob> ...
// A file that cannot be read prints "<path>	ERROR". A model without languages (tiny.en) prints "MONOLINGUAL".
#include "whisper.h"

#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

static int16_t *read_wav(const char *path, long *nsamp) {
    FILE *f = fopen(path, "rb");
    if (!f) return NULL;
    unsigned char h[12];
    int16_t *pcm = NULL;
    *nsamp = 0;
    if (fread(h, 1, 12, f) == 12 && !memcmp(h, "RIFF", 4) && !memcmp(h + 8, "WAVE", 4)) {
        for (;;) {
            unsigned char ch[8];
            if (fread(ch, 1, 8, f) != 8) break;
            unsigned long sz = (unsigned long)ch[4] | ((unsigned long)ch[5] << 8) | ((unsigned long)ch[6] << 16) | ((unsigned long)ch[7] << 24);
            if (!memcmp(ch, "data", 4)) {
                pcm = (int16_t *)malloc(sz ? sz : 2);
                if (pcm) *nsamp = (long)fread(pcm, 2, sz / 2, f);
                break;
            }
            if (fseek(f, (long)(sz + (sz & 1)), SEEK_CUR) != 0) break;
        }
    }
    fclose(f);
    return pcm;
}

int main(int argc, char **argv) {
    if (argc < 3) {
        fprintf(stderr, "usage: %s model.bin file.wav [more.wav ...] [-t threads]\n", argv[0]);
        return 1;
    }
    int threads = 2;
    struct whisper_context_params cp = whisper_context_default_params();
    struct whisper_context *ctx = whisper_init_from_file_with_params(argv[1], cp);
    if (!ctx) {
        fprintf(stderr, "cannot load model %s\n", argv[1]);
        return 2;
    }
    if (!whisper_is_multilingual(ctx)) {
        printf("MONOLINGUAL\n");
        whisper_free(ctx);
        return 0;
    }
    const int n = whisper_lang_max_id() + 1;
    float *probs = (float *)malloc(sizeof(float) * (size_t)n);
    for (int a = 2; a < argc; a++) {
        if (!strcmp(argv[a], "-t") && a + 1 < argc) {
            threads = atoi(argv[++a]);
            continue;
        }
        long nsamp = 0;
        int16_t *pcm = read_wav(argv[a], &nsamp);
        if (!pcm || nsamp <= 0) {
            printf("%s\tERROR\n", argv[a]);
            free(pcm);
            continue;
        }
        float *pf = (float *)malloc(sizeof(float) * (size_t)nsamp);
        for (long i = 0; i < nsamp; i++) pf[i] = pcm[i] / 32768.0f;
        int top = -1;
        if (whisper_pcm_to_mel(ctx, pf, (int)nsamp, threads) == 0) top = whisper_lang_auto_detect(ctx, 0, threads, probs);
        if (top < 0) {
            printf("%s\tERROR\n", argv[a]);
        } else {
            printf("%s\t%s\t%.4f", argv[a], whisper_lang_str(top), probs[top]);
            for (int k = 0; k < n; k++) printf("\t%s=%.4f", whisper_lang_str(k), probs[k]);
            printf("\n");
        }
        free(pf);
        free(pcm);
    }
    free(probs);
    whisper_free(ctx);
    return 0;
}
