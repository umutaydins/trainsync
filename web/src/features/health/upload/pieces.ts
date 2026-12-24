/**
 * The pieces of an upload (P9.20, brief Fixed 4): each starts at the byte the server's count names
 * and holds at most the `piece_bytes` of the API's answer, never a constant of the web. Nothing here
 * reads the file: a piece is a `Blob.slice` of it, which the browser sends from the disk.
 */

/** Bytes `[start, end)` of the file. */
export interface Piece {
  start: number;
  end: number;
}

function isCount(value: number): boolean {
  return Number.isSafeInteger(value) && value >= 0;
}

function checked(received: number, size: number, pieceBytes: number): void {
  if (!isCount(received) || !isCount(size) || !isCount(pieceBytes) || pieceBytes === 0) {
    throw new RangeError("pieces: counts must be whole numbers, piece_bytes above 0");
  }
}

/** The next piece from the server's count, or null when the whole file has arrived. */
export function nextPiece(received: number, size: number, pieceBytes: number): Piece | null {
  checked(received, size, pieceBytes);
  if (received >= size) return null;
  return { start: received, end: Math.min(received + pieceBytes, size) };
}

/** How many pieces the whole file takes. */
export function pieceCount(size: number, pieceBytes: number): number {
  checked(0, size, pieceBytes);
  return Math.ceil(size / pieceBytes);
}

/** Which piece, counted from 1, starts at the server's count; the last once the file has arrived. */
export function pieceNumber(received: number, size: number, pieceBytes: number): number {
  checked(received, size, pieceBytes);
  return Math.min(Math.floor(received / pieceBytes) + 1, pieceCount(size, pieceBytes));
}

/** The piece's bytes, as a slice of the file: nothing of it is read here. */
export function sliceOf(file: Blob, piece: Piece): Blob {
  return file.slice(piece.start, piece.end);
}
