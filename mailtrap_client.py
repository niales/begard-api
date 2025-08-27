"""
Mailtrap Email API client for sending emails via HTTP API instead of SMTP.
"""
import os
import asyncio
from typing import Dict, List, Optional, Any
import httpx
from jinja2 import Environment, FileSystemLoader, select_autoescape
from utils.logging import log_error


class MailtrapClient:
    """Mailtrap API client for sending emails."""
    
    def __init__(self):
        # Use existing environment variables for backward compatibility
        self.api_token =  os.getenv("MAIL_PASSWORD")
        self.sender_email = os.getenv("MAIL_FROM")
        self.sender_name = os.getenv("MAIL_FROM_NAME", "Begard API")
        self.base_url = os.getenv("MAIL_SERVER")
        
        if not self.api_token:
            raise ValueError("MAILTRAP_API_TOKEN (or MAIL_PASSWORD) environment variable is required")
        if not self.sender_email:
            raise ValueError("MAILTRAP_SENDER_EMAIL (or MAIL_FROM) environment variable is required")
        
        # Set up Jinja2 environment for template rendering
        self.jinja_env = Environment(
            loader=FileSystemLoader('templates'),
            autoescape=select_autoescape(['html', 'xml'])
        )
    
    async def send_email(
        self,
        to_email: str,
        subject: str,
        html_content: str,
        text_content: Optional[str] = None,
        template_variables: Optional[Dict[str, Any]] = None
    ) -> bool:
        """
        Send an email via Mailtrap API.
        
        Args:
            to_email: Recipient email address
            subject: Email subject
            html_content: HTML content of the email
            text_content: Plain text content (optional)
            template_variables: Variables for template substitution (optional)
            
        Returns:
            bool: True if email was sent successfully, False otherwise
        """
        headers = {
            "Authorization": f"Bearer {self.api_token}",
            "Content-Type": "application/json"
        }
        
        # Render template variables using Jinja2 if provided
        if template_variables and html_content:
            try:
                template = self.jinja_env.from_string(html_content)
                html_content = template.render(**template_variables)
            except Exception as e:
                print(f"Warning: Failed to render HTML template: {str(e)}")
                # Fallback to simple replacement for basic variables
                for key, value in template_variables.items():
                    placeholder = f"{{{{ {key} }}}}"
                    html_content = html_content.replace(placeholder, str(value))
        
        # Render template variables in text content if provided
        if template_variables and text_content:
            try:
                template = self.jinja_env.from_string(text_content)
                text_content = template.render(**template_variables)
            except Exception as e:
                print(f"Warning: Failed to render text template: {str(e)}")
                # Fallback to simple replacement for basic variables
                for key, value in template_variables.items():
                    placeholder = f"{{{{ {key} }}}}"
                    text_content = text_content.replace(placeholder, str(value))
        
        payload = {
            "from": {
                "email": self.sender_email,
                "name": self.sender_name
            },
            "to": [{"email": to_email}],
            "subject": subject,
            "html": html_content
        }
        
        if text_content:
            payload["text"] = text_content
        
        try:
            async with httpx.AsyncClient() as client:
                response = await client.post(
                    self.base_url,
                    headers=headers,
                    json=payload,
                    timeout=30.0
                )
                
                if response.status_code == 200:
                    return True
                else:
                    print(f"Mailtrap API error: {response.status_code} - {response.text}")
                    return False
                    
        except Exception as e:
            print(f"Failed to send email via Mailtrap API: {str(e)}")
            return False
    
    async def send_template_email(
        self,
        to_email: str,
        subject: str,
        template_path: str,
        template_variables: Dict[str, Any]
    ) -> bool:
        """
        Send an email using an HTML template file with Jinja2 rendering.
        
        Args:
            to_email: Recipient email address
            subject: Email subject
            template_path: Path to the HTML template file (relative to templates directory)
            template_variables: Variables to substitute in the template
            
        Returns:
            bool: True if email was sent successfully, False otherwise
        """
        try:
            # Use Jinja2 to load and render the template
            template = self.jinja_env.get_template(template_path)
            html_content = template.render(**template_variables)
            
            # Send the rendered email (don't pass template_variables again since it's already rendered)
            return await self.send_email(
                to_email=to_email,
                subject=subject,
                html_content=html_content,
                template_variables=None  # Already rendered
            )
            
        except Exception as e:
            print(f"Failed to send template email: {str(e)}")
            return False


# Global instance
_mailtrap_client = None

def get_mailtrap_client() -> MailtrapClient:
    """Get the global Mailtrap client instance."""
    global _mailtrap_client
    if _mailtrap_client is None:
        _mailtrap_client = MailtrapClient()
    return _mailtrap_client
