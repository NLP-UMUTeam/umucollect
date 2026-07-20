from umucollect.connectors.apify.instagram import determine_instagram_result_types


def test_instagram_profile_link_uses_details():
    runs = determine_instagram_result_types(
        "https://www.instagram.com/universidaddemurcia/"
    )

    assert runs == [
        {
            "resultsType": "details",
            "resultsLimit": 1,
        }
    ]


def test_instagram_post_link_uses_posts_and_comments():
    runs = determine_instagram_result_types(
        "https://www.instagram.com/p/ABC123/"
    )

    assert runs == [
        {
            "resultsType": "posts",
            "resultsLimit": 1,
        },
        {
            "resultsType": "comments",
            "resultsLimit": 10,
        },
    ]


def test_instagram_reel_link_uses_posts_and_comments():
    runs = determine_instagram_result_types(
        "https://www.instagram.com/reel/ABC123/"
    )

    assert runs == [
        {
            "resultsType": "posts",
            "resultsLimit": 1,
        },
        {
            "resultsType": "comments",
            "resultsLimit": 10,
        },
    ]