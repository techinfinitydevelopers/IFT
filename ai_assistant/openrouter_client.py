import requests
import json
import time
import base64
import os
from django.conf import settings

MAX_VIDEO_MB = 14  # raw size; base64 must stay under the provider's 20MB body limit


FALLBACK_MODEL = 'anthropic/claude-sonnet-4.6'


class OpenRouterClient:
    """Client for interacting with OpenRouter API with Vision support"""
    
    def __init__(self, api_key=None, usage_sink=None):
        self.api_key = api_key or settings.OPENROUTER_API_KEY
        self.base_url = "https://openrouter.ai/api/v1/chat/completions"
        self.default_model = "anthropic/claude-sonnet-4.5"
        # Optional shared list; each API call appends a usage record so the caller
        # can total tokens + cost across the several calls made per evaluation.
        self.usage_sink = usage_sink

    def _record_usage(self, data, model):
        """Pull token + cost usage out of an OpenRouter response, append it to
        usage_sink (if set), and return (total_tokens, cost_usd)."""
        usage = (data or {}).get('usage') or {}
        total_tokens = usage.get('total_tokens', 0) or 0
        # OpenRouter returns actual spend in `cost` (USD/credits) when the request
        # asks for usage accounting ("usage": {"include": true}).
        cost = usage.get('cost', 0) or 0
        rec = {
            'model': (data or {}).get('model', model),
            'prompt_tokens': usage.get('prompt_tokens', 0) or 0,
            'completion_tokens': usage.get('completion_tokens', 0) or 0,
            'total_tokens': total_tokens,
            'cost': cost,
        }
        if self.usage_sink is not None:
            self.usage_sink.append(rec)
        return total_tokens, cost
        
    def generate_completion(self, system_prompt, user_prompt, model=None, max_tokens=800, images=None):
        """
        Generate a completion from OpenRouter API with optional image support
        """
        if not self.api_key:
            raise ValueError("OpenRouter API key not configured.")
        
        model = model or self.default_model
        
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://ift-platform.local",
            "X-Title": "IFT - India Future Tycoon"
        }
        
        # Build user content
        if not images:
            # For text-only, many providers prefer a simple string
            user_msg_content = user_prompt
        else:
            # Multi-modal format
            user_msg_content = []
            user_msg_content.append({
                "type": "text",
                "text": user_prompt
            })
            
            for img_path in images[:5]:
                try:
                    if os.path.exists(img_path):
                        with open(img_path, 'rb') as f:
                            img_data = base64.b64encode(f.read()).decode('utf-8')
                        
                        ext = img_path.lower().split('.')[-1]
                        media_type = {
                            'jpg': 'image/jpeg', 'jpeg': 'image/jpeg',
                            'png': 'image/png', 'gif': 'image/gif', 'webp': 'image/webp'
                        }.get(ext, 'image/jpeg')
                        
                        user_msg_content.append({
                            "type": "image_url",
                            "image_url": {"url": f"data:{media_type};base64,{img_data}"}
                        })
                except Exception as e:
                    print(f"Failed to load image {img_path}: {e}")
        
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_msg_content}
            ],
            "max_tokens": max_tokens,
            "temperature": 0,
            "seed": 42,
            "top_p": 1,
            "usage": {"include": True}
        }
        
        start_time = time.time()
        
        try:
            response = requests.post(
                self.base_url,
                headers=headers,
                json=payload,
                timeout=60
            )
            
            # Try to get error message from body if it failed
            if not response.ok:
                try:
                    error_data = response.json()
                    error_msg = error_data.get('error', {}).get('message', str(error_data))
                except (ValueError, KeyError):
                    response.raise_for_status()
                else:
                    raise Exception(f"OpenRouter API error: {error_msg}")

            data = response.json()
            processing_time = time.time() - start_time
            total_tokens, cost = self._record_usage(data, model)

            # Provider safety filter sometimes blocks harmless student ideas
            # (e.g. "toxic chemicals", "drone spraying") with empty content.
            # Retry once on the fallback model so the idea still gets scored.
            choice = (data.get('choices') or [{}])[0]
            if (not (choice.get('message') or {}).get('content')
                    and choice.get('finish_reason') == 'content_filter'
                    and model != FALLBACK_MODEL):
                print(f"[OPENROUTER] {model} content_filter -> retrying on {FALLBACK_MODEL}", flush=True)
                return self.generate_completion(system_prompt, user_prompt, model=FALLBACK_MODEL,
                                                max_tokens=max_tokens, images=images)

            return {
                'content': data['choices'][0]['message']['content'],
                'model': data.get('model', model),
                'tokens': total_tokens,
                'cost': cost,
                'time': processing_time,
                'raw_response': json.dumps(data)
            }

        except requests.exceptions.RequestException as e:
            raise Exception(f"OpenRouter API request failed: {str(e)}")
        except (KeyError, IndexError) as e:
            raise Exception(f"Unexpected API response format: {str(e)}")

    def generate_video_completion(self, system_prompt, user_prompt, video_path, model=None, max_tokens=1200):
        """
        Generate a completion with native video support using Gemini.
        Sends video file directly to Gemini 1.5 Flash for full video analysis.
        """
        if not self.api_key:
            raise ValueError("OpenRouter API key not configured.")
        
        # Default to Gemini for video analysis
        model = model or "google/gemini-3.8-flash"
        
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
            "HTTP-Referer": "https://ift-platform.local",
            "X-Title": "IFT - India Future Tycoon"
        }
        
        # Build user content with video
        user_msg_content = []
        user_msg_content.append({
            "type": "text",
            "text": user_prompt
        })
        
        # Encode video as base64
        if video_path and os.path.exists(video_path):
            try:
                # Get video MIME type
                ext = video_path.lower().split('.')[-1]
                video_mime = {
                    'mp4': 'video/mp4',
                    'webm': 'video/webm',
                    'mov': 'video/quicktime',
                    'mpeg': 'video/mpeg',
                    'mpg': 'video/mpeg',
                }.get(ext)

                if not video_mime:
                    raise ValueError(f"Unsupported video format: {ext}. Supported: mp4, webm, mov, mpeg")

                # Provider rejects request bodies > 20,000,000 bytes; base64 adds ~33%,
                # so skip larger videos instead of loading/uploading them for nothing.
                file_size_mb = os.path.getsize(video_path) / (1024 * 1024)
                if file_size_mb > MAX_VIDEO_MB:
                    raise ValueError(f"Video too large for AI analysis ({file_size_mb:.1f}MB, max {MAX_VIDEO_MB}MB)")

                # Read and encode video
                with open(video_path, 'rb') as f:
                    video_data = base64.b64encode(f.read()).decode('utf-8')
                
                # Add video to content using video_url format
                user_msg_content.append({
                    "type": "video_url",
                    "video_url": {"url": f"data:{video_mime};base64,{video_data}"}
                })
                
            except Exception as e:
                print(f"Failed to load video {video_path}: {e}")
                raise
        else:
            raise ValueError(f"Video file not found: {video_path}")
        
        payload = {
            "model": model,
            "messages": [
                {"role": "system", "content": system_prompt},
                {"role": "user", "content": user_msg_content}
            ],
            "max_tokens": max_tokens,
            "temperature": 0,
            "usage": {"include": True}
        }
        
        start_time = time.time()
        
        try:
            response = requests.post(
                self.base_url,
                headers=headers,
                json=payload,
                timeout=300  # 5 min timeout for large video processing
            )

            if not response.ok:
                try:
                    error_data = response.json()
                    error_msg = error_data.get('error', {}).get('message', str(error_data))
                except (ValueError, KeyError):
                    response.raise_for_status()
                else:
                    raise Exception(f"OpenRouter API error: {error_msg}")

            data = response.json()
            processing_time = time.time() - start_time

            if 'choices' not in data:
                error_msg = data.get('error', {}).get('message', '') if isinstance(data.get('error'), dict) else str(data.get('error', ''))
                print(f"[VIDEO API] No 'choices' in response. Keys: {list(data.keys())}. Error: {error_msg}")
                raise Exception(f"Video API error: {error_msg or 'No choices in response'}")

            total_tokens, cost = self._record_usage(data, model)
            return {
                'content': data['choices'][0]['message']['content'],
                'model': data.get('model', model),
                'tokens': total_tokens,
                'cost': cost,
                'time': processing_time,
                'raw_response': json.dumps(data)
            }

        except requests.exceptions.RequestException as e:
            raise Exception(f"OpenRouter API request failed: {str(e)}")
        except (KeyError, IndexError) as e:
            raise Exception(f"Unexpected API response format: {str(e)}")
