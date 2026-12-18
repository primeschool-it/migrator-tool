"""product, 11.0 -> 12.0.

Units of measure moved to their own module (uom) and product attributes were redesigned:
the per-template attribute line and the price extra got new models and tables.
Spec: OpenUpgrade 12.0 base pre-migration (uom renames, done there when product is
installed) and product 12.0.1.2 pre-migration (attributes).
"""

from src.knowledge import Knowledge

KNOWLEDGE = Knowledge(
    module="product",
    status="draft",
    source="OpenUpgrade 12.0 base/12.0.1.3 + product/12.0.1.2 pre-migration",
    rename_models=[
        ("product.uom", "uom.uom"),
        ("product.uom.categ", "uom.category"),
        ("product.attribute.line", "product.template.attribute.line"),
        ("product.attribute.price", "product.template.attribute.value"),
    ],
    rename_tables=[
        ("product_uom", "uom_uom"),
        ("product_uom_categ", "uom_category"),
        ("product_attribute_line", "product_template_attribute_line"),
        ("product_attribute_price", "product_template_attribute_value"),
        ("product_attribute_line_product_attribute_value_rel",
         "product_attribute_value_product_template_attribute_line_rel"),
    ],
    rename_columns={
        "product_attribute_value_product_template_attribute_line_rel": [
            ("product_attribute_line_id", "product_template_attribute_line_id"),
        ],
    },
    rename_fields=[
        ("product.template.attribute.value", "value_id", "product_attribute_value_id"),
    ],
    rename_xmlids=[
        ('product.group_uom', 'uom.group_uom'),
        ('product.product_uom_gram', 'uom.product_uom_gram'),
        ('product.product_uom_qt', 'uom.product_uom_qt'),
        ('product.product_uom_categ_unit', 'uom.product_uom_categ_unit'),
        ('product.product_uom_categ_kgm', 'uom.product_uom_categ_kgm'),
        ('product.product_uom_categ_vol', 'uom.product_uom_categ_vol'),
        ('product.uom_categ_wtime', 'uom.uom_categ_wtime'),
        ('product.uom_categ_length', 'uom.uom_categ_length'),
        ('product.product_uom_unit', 'uom.product_uom_unit'),
        ('product.product_uom_dozen', 'uom.product_uom_dozen'),
        ('product.product_uom_kgm', 'uom.product_uom_kgm'),
        ('product.product_uom_hour', 'uom.product_uom_hour'),
        ('product.product_uom_day', 'uom.product_uom_day'),
        ('product.product_uom_ton', 'uom.product_uom_ton'),
        ('product.product_uom_meter', 'uom.product_uom_meter'),
        ('product.product_uom_km', 'uom.product_uom_km'),
        ('product.product_uom_litre', 'uom.product_uom_litre'),
        ('product.product_uom_lb', 'uom.product_uom_lb'),
        ('product.product_uom_oz', 'uom.product_uom_oz'),
        ('product.product_uom_cm', 'uom.product_uom_cm'),
        ('product.product_uom_inch', 'uom.product_uom_inch'),
        ('product.product_uom_foot', 'uom.product_uom_foot'),
        ('product.product_uom_mile', 'uom.product_uom_mile'),
        ('product.product_uom_floz', 'uom.product_uom_floz'),
        ('product.product_uom_gal', 'uom.product_uom_gal'),
    ],
    notes=[
        "product.attribute.create_variant: v12 changes its meaning (kept as is, not mapped yet)",
    ],
)
