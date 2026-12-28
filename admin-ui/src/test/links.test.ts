import { expect, it } from "vitest";
import * as links from "../lib/links";

const documents = import.meta.glob<string>("../../../docs/*.md", { query: "?raw", import: "default", eager: true });

// The way GitHub turns a heading into an anchor.
const anchor = (heading: string) => heading.toLowerCase().replace(/[^\w\- ]/g, "").replaceAll(" ", "-");

it("points every link to a document at a file and a heading that exist", () => {
  const urls = [...Object.values(links).filter((link) => typeof link === "string"), ...links.readMoreLinks.map((link) => link.href)];
  const toDocuments = urls.filter((url) => url.includes("/docs/"));
  expect(toDocuments.length).toBeGreaterThan(5);
  for (const url of toDocuments) {
    const [file, heading] = url.split("/docs/")[1]!.split("#");
    const text = documents[`../../../docs/${file}`];
    expect(text, url).toBeDefined();
    const headings = [...text!.matchAll(/^#+ (.+)$/gm)].map((match) => anchor(match[1]!));
    if (heading) expect(headings).toContain(heading);
  }
});
