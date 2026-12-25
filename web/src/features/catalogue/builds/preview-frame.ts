/**
 * The frame build previews show in, at the size of the API's medium previews. The API makes
 * those previews and schematic renders fill it exactly (`PREVIEW_RATIO` in
 * `squid/core/media/domain/framing.py`); change both together.
 */
export const PREVIEW_FRAME = { width: 640, height: 400 } as const;
