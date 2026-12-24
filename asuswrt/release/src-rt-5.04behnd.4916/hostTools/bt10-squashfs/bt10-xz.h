/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Included in squashfs-tools 4.6.1 xz_wrapper.c for the BT10 host build. */
static int bt10_xz_compress(void *strm, void *dest, void *src, int size,
	int block_size, int *error)
{
	struct xz_stream *stream = strm;
	size_t best = 0;
	if (stream->filters != 2 || stream->filter[1].filter[0].id != LZMA_FILTER_ARM)
		return xz_compress(strm, dest, src, size, block_size, error);
	/* Only data blocks use multiple encodings. Each candidate is
	 * an ordinary XZ stream with the originally requested dictionary. */
	static const unsigned char modes[][4] = {
		/* filter, lc, lp, pb */
		{0, 3, 0, 2}, {1, 2, 2, 2}, {0, 2, 2, 2},
		{0, 3, 0, 0}, {0, 0, 0, 0}, {0, 1, 3, 3},
		{1, 1, 2, 2}, {1, 0, 2, 2}, {0, 4, 0, 0}
	};
	for (unsigned int i = 0; i < sizeof(modes) / sizeof(modes[0]); i++) {
		const unsigned char *mode = modes[i];
		size_t length = 0;
		if (lzma_lzma_preset(&stream->opt, 6 | LZMA_PRESET_EXTREME)) {
			*error = LZMA_OPTIONS_ERROR;
			return -1;
		}
		stream->opt.dict_size = stream->dictionary_size;
		stream->opt.lc = mode[1];
		stream->opt.lp = mode[2];
		stream->opt.pb = mode[3];
		void *buffer = i ? stream->filter[1].buffer : dest;
		lzma_ret res = lzma_stream_buffer_encode(stream->filter[mode[0]].filter,
			LZMA_CHECK_CRC32, NULL, src, size, buffer, &length, block_size);
		if (res == LZMA_BUF_ERROR)
			continue;
		if (res != LZMA_OK) {
			*error = res;
			return -1;
		}
		if (!best || length < best) {
			if (buffer != dest)
				memcpy(dest, buffer, length);
			best = length;
		}
	}
	return (int) best;
}
