"""Regression checks for defects fixed during the consolidation; synthetic data only."""
import os,threading,unittest
from http.server import BaseHTTPRequestHandler,ThreadingHTTPServer
from urllib.error import URLError
from urllib.request import Request
from unittest.mock import patch
import test_app
import app as module
from extensions import db
from models import EmailDelivery,QuoteMail
from quotations import create_quote,deliver_mail
from resend_client import ResendResult,urlopen

class ConsolidationSecurityTests(unittest.TestCase):
    setUp=test_app.AppTests.setUp
    tearDown=test_app.AppTests.tearDown
    login=test_app.AppTests.login
    csrf_token=test_app.AppTests.csrf_token

    def test_smtp_true_flag_enables_tls(self):
        with self.app.app_context(),patch.dict(os.environ,{'EMAIL_PROVIDER':'smtp','MAIL_SERVER':'smtp.example.invalid',
                'MAIL_DEFAULT_SENDER':'system@example.org','MAIL_USE_TLS':'true','MAIL_MAX_RETRIES':'0'}),patch.object(module.smtplib,'SMTP') as smtp:
            result=module.send_configured_email('recipient@example.org','Fixture','Fixture','fixture')
            self.assertEqual(result.status,'enviado')
            smtp.return_value.__enter__.return_value.starttls.assert_called_once()

    def test_successful_login_rotates_anonymous_csrf_token(self):
        old=self.csrf_token('/admin/login')
        self.login();self.client.get('/admin')
        with self.client.session_transaction() as session:self.assertNotEqual(old,session['_csrf_token'])
        self.assertEqual(self.client.post('/admin/logout',data={'_csrf_token':old}).status_code,400)

    def test_resend_retry_reuses_delivery_and_provider_idempotency_key(self):
        fields=dict(name='Fixture',phone='0000000000',email='',company='',requested_service='Software',description='Synthetic fixture',budget='')
        with self.app.app_context(),patch.dict(os.environ,{'EMAIL_PROVIDER':'resend','RESEND_API_KEY':'re_synthetic_only',
                'RESEND_FROM_EMAIL':'system@example.org','RESEND_MAX_RETRIES':'0'}):
            quote,_=create_quote(fields,'idempotency-regression-fixture')
            job=QuoteMail.query.filter_by(quote_id=quote.id,kind='administrador').one()
            with patch.object(module,'send_resend_email',return_value=ResendResult(False,error='HTTP 503',http_status=503)) as first:
                deliver_mail(job.id,module.send_configured_email)
            delivery_id=job.delivery_id
            with patch.object(module,'send_resend_email',return_value=ResendResult(True,message_id='synthetic-message')) as second:
                deliver_mail(job.id,module.send_configured_email)
            self.assertEqual(first.call_args.kwargs['idempotency_key'],second.call_args.kwargs['idempotency_key'])
            self.assertEqual(job.delivery_id,delivery_id)
            self.assertEqual(EmailDelivery.query.count(),1)
            self.assertEqual(job.status,'ENVIADO')

    def test_email_client_refuses_redirect_before_forwarding_authorization(self):
        # Exercise urllib's actual redirect chain with a synthetic transport, without network dependencies.
        import io
        from email.message import Message
        from urllib.request import HTTPHandler, build_opener as real_build_opener
        from urllib.response import addinfourl
        seen=[]
        class Transport(HTTPHandler):
            def http_open(self,request):
                seen.append(request.full_url)
                headers=Message();headers["Location"]="http://redirect.example.invalid/capture"
                response=addinfourl(io.BytesIO(b""),headers,request.full_url,302)
                response.msg="Found"
                return response
        def opener(*handlers):return real_build_opener(Transport(),*handlers)
        request=Request("http://provider.example.invalid/emails",data=b"{}",headers={"Authorization":"Bearer synthetic-only"})
        with patch("resend_client.build_opener",side_effect=opener),self.assertRaises(URLError):
            urlopen(request,timeout=3)
        self.assertEqual(seen,["http://provider.example.invalid/emails"])
