import scrapy

class NodeItem(scrapy.Item):
    url = scrapy.Field()
    site = scrapy.Field()
    text_snippet = scrapy.Field()

class EdgeItem(scrapy.Item):
    source_url = scrapy.Field()
    target_url = scrapy.Field()