import scrapy

class NodeItem(scrapy.Item):
    url = scrapy.Field()
    site = scrapy.Field()
    title = scrapy.Field()
    text_snippet = scrapy.Field()
    last_modified = scrapy.Field()

class EdgeItem(scrapy.Item):
    source_url = scrapy.Field()
    target_url = scrapy.Field()