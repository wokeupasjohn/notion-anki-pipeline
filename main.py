import requests
import os
import uuid
import genanki
import hashlib
import re

from config import HEADERS, OUTPUT_DIR, MEDIA_DIR

# Helper function to correctly format LaTeX-code in Anki
def parse_rich_text(rich_text):
    result = ""

    for part in rich_text:
        if part["type"] == "text":
            result += part["text"]["content"]

        elif part["type"] == "equation":
            latex = part["equation"]["expression"]
            result += f"\\({latex}\\)"   # inline math for Anki

    return result

# Function to extract the page ID's of the university courses
def get_course_page_ids(parent_page_id):
    course_pages = []

    url = f"https://api.notion.com/v1/blocks/{parent_page_id}/children"
    response = requests.get(url, headers=HEADERS).json()

    modules_flag = False
    for block in response["results"]:
        type_ = block["type"]

        if type_ == "heading_3" and block["heading_3"]["rich_text"][0]["text"]["content"] == "M O D U L E":
            modules_flag = True
        
        if modules_flag:
            if block["type"] == "child_page":
                course_pages_id = block["id"]
                course_pages.append(course_pages_id)

    return course_pages

# Function to get the ID of the data source containing the topics
def get_data_source_id(course_page_id):
    database_id = None

    database_url = f"https://api.notion.com/v1/blocks/{course_page_id}/children"
    response = requests.get(database_url, headers=HEADERS).json()

    for block in response["results"]:
        if block["type"] == "child_database":
            database_id =  block["id"]

    data_source_url = f"https://api.notion.com/v1/databases/{database_id}"
    response = requests.get(data_source_url, headers=HEADERS).json()

    data_source_id = response["data_sources"][0]["id"]

    return data_source_id

# Generic helper function to get all child pages of a page
def get_child_pages(page_id):
    url = f"https://api.notion.com/v1/blocks/{page_id}/children"
    response = requests.get(url, headers=HEADERS).json()
    return response.get("results", [])

# Helper function to determine if a page has child pages
def has_child_pages(page_id):
    children = get_child_pages(page_id)
    return any(child["type"] == "child_page" for child in children)

# 
def get_topic_ids_from_page(page_id):
    children = get_child_pages(page_id)

    child_pages = [c for c in children if c["type"] == "child_page"]

    # If no child pages → this is a leaf
    if not child_pages:
        return [page_id]

    # Otherwise recurse
    leaf_ids = []
    for child in child_pages:
        leaf_ids.extend(
            get_topic_ids_from_page(child["id"])
        )

    return leaf_ids

# Function to get the ID's of all topic pages for a university course
def get_topic_ids(data_source_id):
    url = f"https://api.notion.com/v1/data_sources/{data_source_id}/query"
    response = requests.post(url, headers=HEADERS).json()

    pages = response.get("results", [])

    leaf_ids = []

    for page in pages:
        leaf_ids.extend(get_topic_ids_from_page(page["id"]))

    return leaf_ids

# Function to extract all toggles + answers from a topics page and convert them to the correct format
def get_question_answer_tuples(page_id, headers, media_folder=MEDIA_DIR):
    os.makedirs(media_folder, exist_ok=True)

    url = f"https://api.notion.com/v1/blocks/{page_id}/children"
    response = requests.get(url, headers=headers).json()

    cards = []

    for block in response["results"]:
        if block["type"] == "toggle":
            # build question
            rich_text = block["toggle"]["rich_text"]
            question = parse_rich_text(rich_text)

            # fetch toggle children
            q_id = block["id"]
            q_url = f"https://api.notion.com/v1/blocks/{q_id}/children"
            q_response = requests.get(q_url, headers=headers).json()

            images = []

            for child in q_response["results"]:
                if child["type"] == "image":
                    img = child["image"]

                    if img["type"] == "file":
                        img_url = img["file"]["url"]
                    else:
                        img_url = img["external"]["url"]

                    # create unique filename
                    ext = img_url.split("/")[-1].split("?")[0].split(".")[-1]
                    filename = f"{uuid.uuid4()}.{ext}"
                    path = os.path.join(media_folder, filename)

                    # download image
                    r = requests.get(img_url)
                    r.raise_for_status()
                    with open(path, "wb") as f:
                        f.write(r.content)

                    images.append(f'<img src="{filename}">')

            answer = "<br>".join(images)

            cards.append((question, answer))

    return cards

# Function to generate a deployable anki-deck for a university course
def create_anki_package(cards, deck_name, media_folder=MEDIA_DIR):
    deck_id = int(hashlib.sha1(deck_name.encode()).hexdigest()[:8], 16)
    model_id = 1091735104

    model = genanki.Model(
        model_id,
        "Notion Toggle Model",
        fields=[
            {"name": "Question"},
            {"name": "Answer"},
        ],
        templates=[
            {
                "name": "Card 1",
                "qfmt": "{{Question}}",
                "afmt": "{{FrontSide}}<hr>{{Answer}}",
            }
        ],
    )

    deck = genanki.Deck(deck_id, deck_name)

    for q, a in cards:
        note = genanki.Note(
            model=model,
            fields=[q, a],
        )
        deck.add_note(note)

    media_files = [
        os.path.join(media_folder, f)
        for f in os.listdir(media_folder)
    ] if os.path.exists(media_folder) else []

    package = genanki.Package(deck)
    package.media_files = media_files
    output_path = os.path.join(OUTPUT_DIR, f"{deck_name}.apkg")
    package.write_to_file(output_path)


# Helper function to get the full title of a page
def get_page_title(page_id):
    url = f"https://api.notion.com/v1/pages/{page_id}"
    response = requests.get(url, headers=HEADERS).json()

    for prop in response["properties"].values():
        if prop["type"] == "title":
            return "".join(t["plain_text"] for t in prop["title"])

    return page_id


def main():
    course_page_link = input("Enter COURSE_PAGE_LINK: ").strip()

    # Extract page ID from the page link
    match = re.search(r"([a-f0-9]{32})", course_page_link)
    if not match:
        print("Invalid Notion page link.")
        return
    
    course_page_id = match.group(1)

    course_name = get_page_title(course_page_id)
    print(f"\nProcessing course: {course_name}")

    course_dir = os.path.join(OUTPUT_DIR, course_name)
    os.makedirs(course_dir, exist_ok=True)

    data_source_id = get_data_source_id(course_page_id)
    topic_ids = get_topic_ids(data_source_id)

    for topic_id in topic_ids:
        topic_name = get_page_title(topic_id)
        print(f"\nProcessing topic: {topic_name}")

        topic_media_dir = os.path.join(course_dir, topic_name, "media")
        os.makedirs(topic_media_dir, exist_ok=True)

        cards = get_question_answer_tuples(topic_id, HEADERS, topic_media_dir)

        print(f"Collected {len(cards)} cards")

        if cards:
            deck_name = topic_name

            output_path = os.path.join(course_dir, topic_name, f"{deck_name}.apkg")

            create_anki_package(cards, deck_name, topic_media_dir)

            print(f"Exported to {output_path}")
        else:
            print("No cards found.")


if __name__ == "__main__":
    main()