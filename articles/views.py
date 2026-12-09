from django.http import JsonResponse
from django.views.decorators.http import require_POST
from django.db.models import F
from home.permissions import can_use_admin
from home.theme import themed_template
from .models import Article

@require_POST
def track_read_fully(request):
    try:
        article_id = int(request.POST.get('article_id', ''))
    except ValueError:
        return JsonResponse({'status': 'error', 'message': 'Missing or invalid article_id'}, status=400)

    # Analytics: people who can sign in to the admin aren't counted.
    if not can_use_admin(request.user):
        read_articles = request.session.get('read_articles_fully', [])
        
        if article_id not in read_articles:
            Article.objects.filter(pk=article_id).update(read_fully_count=F('read_fully_count') + 1)
            read_articles.append(article_id)
            request.session['read_articles_fully'] = read_articles
            return JsonResponse({'status': 'success', 'message': 'Read count incremented'})
        
        return JsonResponse({'status': 'ignored', 'message': 'Already counted in this session'})
    
    return JsonResponse({'status': 'ignored', 'message': 'Staff views not counted'})

from django.shortcuts import render, get_object_or_404
from taggit.models import Tag

def tag_detail(request, tag):
    tag_obj = Tag.objects.filter(name=tag).first()
    if tag_obj:
        articles = Article.objects.live().filter(tags__name=tag_obj.name).order_by('-first_published_at')
    else:
        articles = []
    
    return render(request, themed_template(request, 'articles/tag_detail.html'), {
        'tag_name': tag_obj.name if tag_obj else tag,
        'articles': articles,
    })

from wagtail.documents import get_document_model

def media_player(request, doc_id):
    Document = get_document_model()
    doc = get_object_or_404(Document, id=doc_id)
    
    import os
    _, ext = os.path.splitext(doc.file.name)
    ext = ext.lower().lstrip('.')
    
    is_video = ext in ['mp4', 'webm', 'ogg', 'ogv', 'mov', 'm4v', 'avi', 'mkv', '3gp']
    is_audio = ext in ['mp3', 'wav', 'ogg', 'm4a', 'aac', 'flac', 'opus', 'oga', 'wma', 'amr']
    
    return render(request, themed_template(request, 'articles/media_player.html'), {
        'doc': doc,
        'is_video': is_video,
        'is_audio': is_audio,
    })
