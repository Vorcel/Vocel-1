import api, { API, fileUrl, proposalUrl } from "../api";

jest.mock("axios", () => jest.requireActual("axios/dist/browser/axios.cjs"));

test("downloads privados usam apenas identificadores e formato", () => {
  expect(api.defaults.withCredentials).toBe(true);
  expect(fileUrl("a/b")).toBe(API + "/files/a%2Fb");
  expect(proposalUrl("a")).toBe(API + "/bids/a/proposta/preview.pdf");
  for (const format of ["pdf", "docx"]) {
    expect(proposalUrl("a", "b&c", format)).toBe(API + "/bids/a/proposta/download?format=" + format + "&pid=b%26c");
  }
});
