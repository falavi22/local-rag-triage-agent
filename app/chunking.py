
from langchain_text_splitters import RecursiveCharacterTextSplitter

CHUNK_SIZE = 900
CHUNK_OVERLAP = 150

splitter = RecursiveCharacterTextSplitter(
    chunk_size=CHUNK_SIZE,
    chunk_overlap=CHUNK_OVERLAP,
    separators=[
        "\n\n",
        "\n",
        ". ",
        "? ",
        "! ",
        "; ",
        " ",
        ""
    ],
    keep_separator=True,
    strip_whitespace=True
)


def split_text(text):
    if not isinstance(text, str):
        raise TypeError("Input must be a string")

    if not text.strip():
        return []

    chunks = splitter.split_text(text)

    return [
        chunk
        for chunk in chunks
        if chunk.strip()
    ]

