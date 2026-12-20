import scrapy

class NodeItem(scrapy.Item):
    url = scrapy.Field()
    domain = scrapy.Field()
    title = scrapy.Field()
    text_snippet = scrapy.Field()
    last_modified = scrapy.Field()
    keyword_frequencies = scrapy.Field()
    depth = scrapy.Field()
    status = scrapy.Field(default='crawled')

class EdgeItem(scrapy.Item):
    source_url = scrapy.Field()
    target_url = scrapy.Field()