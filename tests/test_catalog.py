"""Phase 2 tests: product list, filters, search, detail page, escaping."""


def test_home_shows_categories_and_popular(client, sample_db):
    html = client.get("/").text
    assert "Packaging items" in html
    assert "Popular products" in html


def test_product_list_shows_all_visible(client, sample_db):
    response = client.get("/products")
    assert response.status_code == 200
    assert "12 products" in response.text


def test_category_filter(client, sample_db):
    html = client.get("/products?category=household").text
    assert "Bucket" in html
    assert "Carry bag" not in html


def test_use_filter(client, sample_db):
    html = client.get("/products?use=cleaning").text
    assert "Bucket" in html and "Dustbin" in html
    assert "Serving tray" not in html


def test_unknown_filter_values_are_ignored(client, sample_db):
    response = client.get("/products?use=DROP TABLE&category=../../etc&page=abc")
    assert response.status_code == 200
    assert "12 products" in response.text


def test_search(client, sample_db):
    html = client.get("/products?q=container").text
    assert "Food container with lid" in html
    assert "Bucket" not in html


def test_search_wildcards_are_literal(client, sample_db):
    # "%" must not match everything
    assert "0 results" in client.get("/products?q=%25").text


def test_search_term_is_escaped(client, sample_db):
    html = client.get("/products?q=<script>alert(1)</script>").text
    assert "<script>alert(1)</script>" not in html
    assert "&lt;script&gt;" in html


def test_product_detail(client, sample_db):
    response = client.get("/products/sample-bucket")
    assert response.status_code == 200
    html = response.text
    assert "Bucket" in html
    assert "Rs 300" in html
    assert "Price updated on" in html
    assert "You may also need" in html


def test_product_view_is_counted(client, sample_db):
    client.get("/products/sample-bucket")
    client.get("/products/sample-bucket")
    row = sample_db.execute(
        "SELECT SUM(view_count) AS n FROM product_views v JOIN products p ON p.id = v.product_id "
        "WHERE p.slug = 'sample-bucket'"
    ).fetchone()
    assert row["n"] == 2


def test_hidden_product_is_not_found(client, sample_db):
    with sample_db.transaction():
        sample_db.execute("UPDATE products SET is_visible = FALSE WHERE slug = 'sample-bucket'")
    assert client.get("/products/sample-bucket").status_code == 404
    assert "11 products" in client.get("/products").text


def test_unknown_product_is_404(client, sample_db):
    assert client.get("/products/no-such-thing").status_code == 404
    assert client.get("/products/Bad_Slug!").status_code == 404


def test_stock_badges(client, sample_db):
    html = client.get("/products").text
    assert "Out of stock" in html
    assert "Low stock" in html
    assert "In stock" in html


def test_bulk_only_shows_quotation_not_price(client, sample_db):
    html = client.get("/products/sample-food-container-bulk").text
    assert "Bulk quotation" in html
    assert "Rs 1,000" not in html
