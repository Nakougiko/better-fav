"""Links: normalisation, duplicates, supported sites, TikTok data export."""
import fnmatch

from app.main import tiktok_export_links
from app.pipeline import canonical_url, is_supported, same_video_pattern


def like(value: str, pattern: str) -> bool:
    return fnmatch.fnmatch(value, pattern.replace("%", "*"))


def test_tracking_parameters_and_trailing_slash_are_dropped():
    assert canonical_url("https://www.tiktok.com/@a/video/123/?is_from_webapp=1") == \
        "https://www.tiktok.com/@a/video/123"
    assert canonical_url("https://www.tiktokv.com/share/video/123/") == \
        "https://www.tiktokv.com/share/video/123"
    assert canonical_url("https://www.instagram.com/reel/AbC_1/?igsh=xyz") == \
        "https://www.instagram.com/reel/AbC_1"


def test_same_post_under_different_links_is_recognised():
    export_link = canonical_url("https://www.tiktokv.com/share/video/123/")
    assert like(export_link, same_video_pattern("https://www.tiktok.com/@someone/video/123"))
    assert like("https://www.instagram.com/reel/AbC_1",
                same_video_pattern("https://www.instagram.com/p/AbC_1"))
    assert same_video_pattern("https://example.com/video/123") is None


def test_supported_sites():
    assert is_supported("https://www.tiktok.com/@a/video/123")
    assert is_supported("https://www.tiktok.com/@a/photo/123")  # photo posts: gallery-dl
    assert is_supported("https://www.youtube.com/shorts/abcdefghijk")
    assert not is_supported("https://www.icloud.com/shortcuts/abc")
    assert not is_supported("https://example.com/blog/post")


def test_tiktok_export_keeps_videos_only_and_separates_likes():
    export = {"Likes and Favorites": {
        "Favorite Videos": {"FavoriteVideoList": [
            {"Date": "2026-01-01", "Link": "https://www.tiktokv.com/share/video/1/"},
            {"Date": "2026-01-02", "Link": "https://www.tiktokv.com/share/video/2/"}]},
        "Like List": {"ItemFavoriteList": [
            {"date": "2026-01-03", "link": "https://www.tiktokv.com/share/video/3/"}]},
        "Favorite Sounds": {"FavoriteSoundList": [
            {"Date": "2026-01-04", "Link": "https://m.tiktok.com/h5/share/music/9.html"}]},
        "Favorite Hashtags": {"FavoriteHashtagList": [
            {"Date": "2026-01-05", "Link": "https://m.tiktok.com/h5/share/tag/8.html"}]},
    }}
    links = tiktok_export_links(export)
    assert len(links["favorites"]) == 2  # not filed as likes ("Likes and Favorites" root)
    assert links["likes"] == ["https://www.tiktokv.com/share/video/3/"]
