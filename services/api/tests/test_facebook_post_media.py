"""One Facebook feed row -> the posts shape: media split by kind, never guessed."""
from app.modules.channels.meta.router import _fb_post_out


def test_photo_video_and_audio_are_separated():
    row = {
        "id": "p1",
        "message": "hi",
        "attachments": {
            "data": [
                {"media_type": "photo", "media": {"image": {"src": "https://img/1.jpg"}}},
                {
                    "media_type": "video",
                    "media": {
                        "source": "https://vid/1.mp4",
                        "image": {"src": "https://img/thumb.jpg"},
                    },
                },
                {"media_type": "music", "media": {"source": "https://aud/1.mp3"}},
            ]
        },
    }

    out = _fb_post_out(row)

    assert out.images == ["https://img/1.jpg"]
    assert out.videos == ["https://vid/1.mp4"]
    assert out.audios == ["https://aud/1.mp3"]


def test_carousel_subattachments_are_classified_too():
    row = {
        "id": "p2",
        "attachments": {
            "data": [
                {
                    "media_type": "album",
                    "subattachments": {
                        "data": [
                            {"media": {"image": {"src": "https://img/a.jpg"}}},
                            {"media": {"source": "https://vid/b.mp4"}},
                        ]
                    },
                }
            ]
        },
    }

    out = _fb_post_out(row)

    assert out.images == ["https://img/a.jpg"]
    assert out.videos == ["https://vid/b.mp4"]
    assert out.audios == []


def test_the_feed_request_asks_for_the_attachment_media_field():
    """Regression: without `media` in the fields list Graph returns no URLs.

    The mapping was correct but the request only asked for subattachment
    media, so every real post came back with no image and no video (the
    dialog silently fell back to the thumbnail).
    """
    import inspect

    from app.modules.channels.meta.providers import facebook as fb_module

    source = inspect.getsource(fb_module.FacebookAdapter.get_page_feed)
    assert "attachments{" in source
    assert "media_type,media," in source
