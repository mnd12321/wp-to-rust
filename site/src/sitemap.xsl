<?xml version="1.0" encoding="UTF-8"?>
<xsl:stylesheet version="1.0" xmlns:xsl="http://www.w3.org/1999/XSL/Transform"
 xmlns:s="http://www.sitemaps.org/schemas/sitemap/0.9"
 xmlns:n="http://www.google.com/schemas/sitemap-news/0.9"
 xmlns:v="http://www.google.com/schemas/sitemap-video/1.1" xmlns:k="http://www.opengis.net/kml/2.2"
 exclude-result-prefixes="s n v k">
 <xsl:output method="html" encoding="UTF-8"/>
 <xsl:template match="/">
  <xsl:variable name="origin" select="'https://econmingle.com'"/>
  <xsl:variable name="news" select="s:urlset/namespace::*[.='http://www.google.com/schemas/sitemap-news/0.9']"/>
  <xsl:variable name="heading">
   <xsl:choose>
    <xsl:when test="$news">뉴스 사이트맵</xsl:when>
    <xsl:when test="s:sitemapindex">사이트맵 색인</xsl:when>
    <xsl:when test="s:urlset/s:url/v:video">영상 사이트맵</xsl:when>
    <xsl:otherwise>사이트맵</xsl:otherwise>
   </xsl:choose>
  </xsl:variable>
  <html lang="ko">
   <head><meta name="viewport" content="width=device-width, initial-scale=1"/>
    <title>이콘밍글 <xsl:value-of select="$heading"/></title>
    <style>body{margin:3rem auto;padding:0 1rem;max-width:72rem;color:#0b2536;font:16px/1.6 system-ui,sans-serif}a{color:#155ab4}table{width:100%;border-collapse:collapse}th,td{text-align:left;padding:.8rem;border-bottom:1px solid #dce2e9;overflow-wrap:anywhere}th{background:#f3f6fa}time{font-size:.875rem}small{display:block}</style>
   </head>
   <body><main><a href="/">이콘밍글</a>
    <xsl:choose>
     <xsl:when test="k:kml"><h1>매체 위치</h1><p><xsl:value-of select="//k:Placemark/k:name"/></p><p><xsl:value-of select="//k:Placemark/k:address"/></p></xsl:when>
     <xsl:otherwise><h1><xsl:value-of select="$heading"/></h1>
      <xsl:if test="$news"><p>최근 48시간 동안 발행한 기사입니다. 발행일은 협정 세계시(UTC)로 표시합니다.</p></xsl:if>
      <p><xsl:value-of select="count(s:sitemapindex/s:sitemap|s:urlset/s:url)"/>개 주소</p>
      <table><thead><tr><th scope="col">주소</th><th scope="col"><xsl:choose>
       <xsl:when test="s:sitemapindex">수정일 또는 수록 기간</xsl:when>
       <xsl:when test="$news">발행일(UTC)</xsl:when>
       <xsl:otherwise>수정일 또는 발행일</xsl:otherwise>
      </xsl:choose></th></tr></thead>
       <tbody><xsl:for-each select="s:sitemapindex/s:sitemap|s:urlset/s:url">
        <xsl:variable name="path" select="substring-after(s:loc, $origin)"/>
        <tr><td><a>
         <xsl:if test="starts-with(s:loc,concat($origin,'/')) and not(starts-with($path,'//')) and not(contains($path,'&#92;'))">
          <xsl:attribute name="href"><xsl:value-of select="$path"/></xsl:attribute>
         </xsl:if>
         <xsl:value-of select="s:loc"/>
        </a>
         <small><xsl:value-of select="n:news/n:title|v:video/v:title"/></small></td>
         <td><xsl:choose>
          <xsl:when test="self::s:sitemap and starts-with($path,'/news-sitemap')">최근 48시간</xsl:when>
          <xsl:when test="s:lastmod|n:news/n:publication_date|v:video/v:publication_date">
           <time><xsl:value-of select="s:lastmod|n:news/n:publication_date|v:video/v:publication_date"/></time>
          </xsl:when>
         </xsl:choose></td></tr>
       </xsl:for-each></tbody></table>
     </xsl:otherwise>
    </xsl:choose>
   </main></body>
  </html>
 </xsl:template>
</xsl:stylesheet>
