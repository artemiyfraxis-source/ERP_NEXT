import { describe, expect, it } from "vitest";
import { pdfPageCount } from "./printPages";

const bytes = (text: string) => Uint8Array.from(text, (char) => char.charCodeAt(0));

describe("pdfPageCount", () => {
  it("takes the page tree's Count whatever the key order", () => {
    expect(pdfPageCount(bytes("<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >> << /Type /Page /Parent 1 0 R >>"))).toBe(2);
    expect(pdfPageCount(bytes("<< /Count 5 /Kids [3 0 R] /Type /Pages >>"))).toBe(5);
  });
  it("counts the leaves when the tree is not readable", () => {
    expect(pdfPageCount(bytes("<< /Type /Page >> << /Type /Page >> << /Type/Page/Parent 1 0 R >>"))).toBe(3);
  });
  it("is unknown for packed objects", () => {
    expect(pdfPageCount(bytes("%PDF-1.5 stream\u0001\u0002 endstream"))).toBeNull();
  });
});
