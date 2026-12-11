def test_contents_list_every_section(client):
    wording, manual = client.get("/api/documents").json()
    assert (wording["document"], wording["title"]) == ("wording", "Policy wording")
    assert (manual["document"], manual["title"]) == ("manual", "Claims manual")
    assert [s["number"] for s in wording["sections"]] == [str(n) for n in range(1, 13)]
    assert len(manual["sections"]) == 14
    assert manual["sections"][8] == {"number": "9", "title": "9. Repeat claims"}
    assert set(manual["sections"][0]) == {"number", "title"}


def test_read_one_section(client):
    section = client.get("/api/documents/manual/sections/10").json()
    assert section["title"] == "10. Meals without receipts"
    assert section["text"].startswith("## 10. Meals without receipts\n")
    assert "## 11." not in section["text"]
    assert "Customer data" not in section["text"]


def test_wording_section(client):
    section = client.get("/api/documents/wording/sections/5").json()
    assert section["title"] == "5. Baggage and Personal Effects"
    assert section["document"] == "wording"


def test_unknown_sections_are_not_found(client):
    assert client.get("/api/documents/manual/sections/99").status_code == 404
    response = client.get("/api/documents/evals/sections/1")
    assert response.status_code == 404
    assert response.json()["detail"] == "Document evals not found"


def search(client, query):
    return client.get("/api/documents/search", params={"query": query})


def test_search_finds_the_paragraphs_that_mention_a_phrase(client):
    matches = search(client, "WILD ANIMAL").json()
    assert [(m["document"], m["number"]) for m in matches] == [("manual", "7")]
    (excerpt,) = matches[0]["excerpts"]
    assert excerpt.startswith("**Wild animals.** A loss caused by a wild animal")


def test_search_matches_a_section_title(client):
    titled = [m for m in search(client, "repeat claims").json() if m["number"] == "9"]
    assert titled == [
        {
            "document": "manual",
            "number": "9",
            "title": "9. Repeat claims",
            "excerpts": [],
        }
    ]


def test_search_with_no_matches(client):
    assert search(client, "submarine").json() == []


def test_search_needs_a_query(client):
    assert search(client, "").status_code == 422
    assert client.get("/api/documents/search").status_code == 422
