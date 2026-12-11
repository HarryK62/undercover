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
